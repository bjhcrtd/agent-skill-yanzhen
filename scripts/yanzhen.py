#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""yanzhen (pinyin of "verify truth") - the pre-delivery verification gate.

Single file, standard library only. Five subcommands:
    receipt / freeze / prove / judge / revise
plus --selftest and --fixtures.

No network, no git, no third-party packages, no hooks.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

# ------------------------------------------------------------------ constants

TOOL_VERSION = "1.0.0"
CONTRACT_SCHEMA = "yanzhen.contract/1"
EVIDENCE_SCHEMA = "yanzhen.evidence/1"
STATE_SCHEMA = "yanzhen.state/1"

DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 300
OUT_HEAD_CHARS = 2000
SUMMARY_CLIP = 120
CELL_CLIP = 30
MODE_CLIP = 80
FRAG_DETAIL = 16
MAX_TEXT_CHARS = 4000000
MAX_ATTEST_BYTES = 8 * 1024 * 1024
GENESIS_HASH = "0" * 64

BANNED = ("已完成", "可以交付", "全部通过")
FOLD_MAP = (("已完成", "已\u00b7完成"), ("可以交付", "可\u00b7以交付"), ("全部通过", "全\u00b7部通过"))

EXIT_OK = 0
EXIT_BLOCKED = 1
EXIT_INPUT = 2

SKILL_DIR = Path(__file__).resolve().parent.parent
FIXTURE_DIR = SKILL_DIR / "tests" / "fixtures"

ZERO_WIDTH = "\ufeff\u200b\u200c\u200d"
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,15}$")
PLACEHOLDER_RE = re.compile(r"\$\{[^}]*\}")
NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")
VAGUE_WORDS = ("尽量", "尽可能", "友好", "良好", "合理", "完善", "优化", "提升", "基本", "差不多")
TRIVIAL_BINS = ("echo", "printf", "true", "false", ":")

STATUS_LABELS = {
    "verified": "达成",
    "unverified": "未验证",
    "stale": "失效",
    "rejected": "被拒",
    "awaiting-user": "待确认",
    "blocked-external": "外部阻塞",
}
CLASS_LABELS = {"machine": "机器验证", "attested": "判读验证", "user": "用户确认"}

CATEGORY_ORDER = [
    "no-evidence",
    "artifact-changed",
    "item-revised",
    "exit-code-mismatch",
    "command-timeout",
    "command-unavailable",
    "observation-unmet",
    "quote-not-found",
    "awaiting-user",
    "external-blocked",
    "ledger-integrity",
]
BUCKET_ORDER = ["阻塞", "待补证", "待确认", "外部阻塞"]

CATEGORIES = {
    "no-evidence": {
        "label": "无证据",
        "fix": "重跑取证：该条尚无证据记录，先执行取证再裁决",
        "bucket": "待补证",
    },
    "artifact-changed": {
        "label": "产物已变更致证据失效",
        "fix": "重新取证：产物哈希与取证时不一致，重跑该条取证并复核产物",
        "bucket": "待补证",
    },
    "item-revised": {
        "label": "条目已修订致证据失效",
        "fix": "重新取证：条目已修订，旧证据作废；按现行条目重跑取证",
        "bucket": "待补证",
    },
    "exit-code-mismatch": {
        "label": "命令退出码不符预期",
        "fix": "重跑该条检查命令，使其退出码符合声明",
        "bucket": "阻塞",
    },
    "command-timeout": {
        "label": "命令超时",
        "fix": "延长该条 timeout 或让命令更快结束，重跑；确认命令不会等待交互输入",
        "bucket": "阻塞",
    },
    "command-unavailable": {
        "label": "命令不可执行",
        "fix": "检查 command 首元素可执行文件与 cwd 是否存在，再重跑",
        "bucket": "阻塞",
    },
    "observation-unmet": {
        "label": "观测未达成",
        "fix": "重跑并确认声明的产物已生成、且 stdout 命中声明的模式",
        "bucket": "阻塞",
    },
    "quote-not-found": {
        "label": "引文无法定位",
        "fix": "核对产物当前文本并提交逐字引文（忽略空白差异），或修订该条",
        "bucket": "阻塞",
    },
    "awaiting-user": {
        "label": "待用户确认",
        "fix": "取得用户对该项的原话表态，并按模式交回证据",
        "bucket": "待确认",
    },
    "external-blocked": {
        "label": "外部阻塞",
        "fix": "外部状态本技能读不到，请由用户确认，或改由可读回执替代",
        "bucket": "外部阻塞",
    },
    "ledger-integrity": {
        "label": "台账完整性失败",
        "fix": "台账被改动或损坏；从备份恢复台账，或按现行契约重新立约（旧台账归档保留）",
        "bucket": "阻塞",
    },
}


class ArgsError(Exception):
    """Raised instead of argparse's default SystemExit(2) so we can print our block."""


# ------------------------------------------------------------- text and hash

def canonical_bytes(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def record_hash(rec):
    body = {k: v for k, v in rec.items() if k != "hash"}
    return sha256_hex(canonical_bytes(body))


def item_digest(item):
    body = {k: v for k, v in item.items() if k != "digest"}
    return sha256_hex(canonical_bytes(body))


def q(value):
    return '"' + str(value) + '"'


def clean(text):
    return " ".join(str(text).split())


def clip_raw(text, limit):
    return text if len(text) <= limit else text[:limit - 1] + "\u2026"


def clip_summary(text):
    return clip_raw(clean(text), SUMMARY_CLIP)


def frag(text, limit=CELL_CLIP):
    t = clean(text)
    return t if len(t) <= limit else t[:limit] + "\u2026"


def cell_text(text, limit):
    return clip_raw(clean(text), limit).replace("|", "\\|")


def fold_banned(text):
    out = str(text)
    for src, dst in FOLD_MAP:
        out = out.replace(src, dst)
    return out


def norm_with_map(text):
    """NFKC + whitespace folding, keeping a map from normalized index to source index."""
    chars = []
    index_map = []
    prev_space = False
    for i, ch in enumerate(text):
        if ch in ZERO_WIDTH:
            continue
        folded = unicodedata.normalize("NFKC", ch)
        if not folded:
            continue
        for c in folded:
            if c.isspace():
                if prev_space:
                    continue
                chars.append(" ")
                index_map.append(i)
                prev_space = True
            else:
                chars.append(c)
                index_map.append(i)
                prev_space = False
    return "".join(chars), index_map


def norm_text(text):
    return norm_with_map(text)[0]


def locate(quote, text):
    """Locate a verbatim quote in text. Case sensitive, whitespace tolerant."""
    nq = norm_text(quote).strip()
    if not nq:
        return None
    nt, index_map = norm_with_map(text)
    pos = nt.find(nq)
    if pos < 0:
        return None
    start = index_map[pos]
    line = text.count("\n", 0, start) + 1
    return {"line": line, "offset": start}


def read_text_of(path, display):
    """Extract plain text of an artifact. Returns (text, error_detail)."""
    try:
        if not path.is_file():
            return None, "产物不存在：%s" % display
        size = path.stat().st_size
    except OSError:
        return None, "产物不存在：%s" % display
    if size > MAX_ATTEST_BYTES:
        return None, "产物过大：%s" % display
    try:
        raw = path.read_bytes()
    except OSError:
        return None, "产物无法按文本解析：%s" % display
    if path.suffix.lower() == ".pdf" or raw[:4] == b"%PDF":
        return None, "产物无法按文本解析：%s" % display
    if path.suffix.lower() in (".docx", ".xlsx", ".pptx") or zipfile.is_zipfile(str(path)):
        text = _text_from_zip(path)
        if text is None:
            return None, "产物无法按文本解析：%s" % display
        if len(text) > MAX_TEXT_CHARS:
            return None, "产物过大：%s" % display
        return text, None
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            text = raw.decode("utf-16")
        except UnicodeDecodeError:
            return None, "产物无法按文本解析：%s" % display
    else:
        if b"\x00" in raw:
            return None, "产物无法按文本解析：%s" % display
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return None, "产物无法按文本解析：%s" % display
    if len(text) > MAX_TEXT_CHARS:
        return None, "产物过大：%s" % display
    return text, None


def _text_from_zip(path):
    try:
        with zipfile.ZipFile(str(path)) as zf:
            names = [n for n in zf.namelist() if n.lower().endswith(".xml")]
            if not names:
                return None
            chunks = []
            for name in names:
                try:
                    root = ET.fromstring(zf.read(name))
                except ET.ParseError:
                    return None
                chunks.append("\n".join(root.itertext()))
            return "\n".join(chunks)
    except (zipfile.BadZipFile, OSError, KeyError, RuntimeError):
        return None


def write_text_file(path, text):
    with open(str(path), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def append_text_file(path, text):
    with open(str(path), "a", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def dump_json(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def display_path(path):
    try:
        rel = os.path.relpath(str(Path(path).resolve()), os.getcwd())
    except (OSError, ValueError):
        return Path(path).name
    if rel.startswith(".."):
        return Path(path).name
    return rel.replace("\\", "/")


def rel_display(path, workdir):
    try:
        rel = Path(path).resolve().relative_to(Path(workdir).resolve())
        return rel.as_posix()
    except (ValueError, OSError):
        return Path(path).name


def emit_warnings(warnings):
    for w in warnings:
        sys.stderr.write("warning: [%s] %s\n" % (w["code"], w["msg"]))


def warn(bucket, code, msg):
    bucket.append({"code": code, "msg": msg})


def err(bucket, code, msg):
    bucket.append({"code": code, "msg": msg})


# ------------------------------------------------------------------- contract

def load_contract(spec):
    """Read a contract from a file path or from stdin ("-")."""
    if spec == "-":
        try:
            raw = sys.stdin.buffer.read()
        except Exception:
            return None, {"code": "E-CONTRACT-READ", "msg": "无法读取标准输入（--contract -）"}
    else:
        path = Path(spec)
        try:
            raw = path.read_bytes()
        except OSError as exc:
            return None, {"code": "E-CONTRACT-READ",
                          "msg": "契约文件读不到：%s（%s）" % (display_path(path), exc.strerror or exc)}
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None, {"code": "E-CONTRACT-JSON", "msg": "契约文件不是 UTF-8 文本"}
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, {"code": "E-CONTRACT-JSON",
                      "msg": "契约不是合法 JSON：第 %d 行第 %d 列 %s" % (exc.lineno, exc.colno, exc.msg)}
    return doc, None


def path_problem(value, workdir, field):
    """Return (code, message) when a relative path is unusable, else None."""
    if not isinstance(value, str) or not value.strip():
        return ("E-ITEM-FIELDS", "%s 必须是非空字符串" % field)
    flat = value.replace("\\", "/")
    if flat.startswith("/") or re.match(r"^[A-Za-z]:", flat) or os.path.isabs(value):
        return ("E-PATH-ABSOLUTE", "%s 不许绝对路径：%s" % (field, value))
    if ".." in [part for part in flat.split("/") if part != ""]:
        return ("E-PATH-ESCAPE", "%s 不许含 .. 越界：%s" % (field, value))
    try:
        resolved = (Path(workdir) / value).resolve()
        resolved.relative_to(Path(workdir).resolve())
    except ValueError:
        return ("E-PATH-ESCAPE", "%s 解析后越出工作区：%s" % (field, value))
    except OSError:
        return ("E-PATH-ESCAPE", "%s 无法解析：%s" % (field, value))
    return None


def validate_expect(expect, where, errors, warnings, workdir, iid):
    code_value = expect.get("exit_code", 0)
    if isinstance(code_value, bool) or not isinstance(code_value, int):
        err(errors, "E-ITEM-FIELDS", "%s：expect.exit_code 必须是整数" % where)
    observations = 0
    for key in ("stdout_has", "stdout_absent"):
        value = expect.get(key, [])
        if not isinstance(value, list) or any((not isinstance(x, str)) or x == "" for x in value):
            err(errors, "E-ITEM-FIELDS", "%s：expect.%s 必须是非空字符串数组" % (where, key))
            continue
        observations += len(value)
        for pattern in value:
            if pattern.startswith("re:"):
                try:
                    re.compile(pattern[3:])
                except re.error as exc:
                    err(errors, "E-PATTERN-REGEX", "%s：expect.%s 的正则无法编译：%s（%s）" % (where, key, pattern, exc))
    artifacts = expect.get("artifacts", [])
    if not isinstance(artifacts, list) or any((not isinstance(x, str)) or x == "" for x in artifacts):
        err(errors, "E-ITEM-FIELDS", "%s：expect.artifacts 必须是路径字符串数组" % where)
    else:
        observations += len(artifacts)
        for rel in artifacts:
            problem = path_problem(rel, workdir, "expect.artifacts")
            if problem:
                err(errors, problem[0], "%s：%s" % (where, problem[1]))
    for key in expect:
        if key not in ("exit_code", "stdout_has", "stdout_absent", "artifacts"):
            warn(warnings, "W-UNKNOWN-FIELD", "%s：expect 里的未知字段 %s 已忽略" % (where, key))
    if observations == 0:
        err(errors, "E-MACHINE-NO-OBSERVATION",
            "%s：machine 条目只声明了期望退出码；至少还要一项非退出码观测"
            "（expect.artifacts 或 expect.stdout_has/stdout_absent）" % where)


def validate_contract(doc, mode, workdir):
    """Validate a contract document. Returns (errors, warnings)."""
    errors = []
    warnings = []
    if not isinstance(doc, dict):
        err(errors, "E-CONTRACT-SCHEMA", "契约顶层必须是 JSON 对象")
        return errors, warnings
    if doc.get("schema") != CONTRACT_SCHEMA:
        err(errors, "E-CONTRACT-SCHEMA", "schema 字段必须等于 %s" % CONTRACT_SCHEMA)
    source = doc.get("source")
    src_text = None
    if not isinstance(source, dict):
        err(errors, "E-SOURCE-TEXT", "缺少 source 对象（至少要有 kind 与 text）")
    else:
        if source.get("kind") not in ("user-message", "user-file", "task-ticket"):
            err(errors, "E-SOURCE-TEXT",
                "source.kind 必须是 user-message / user-file / task-ticket，实际：%s" % json.dumps(source.get("kind"), ensure_ascii=False))
        if not isinstance(source.get("ref", ""), str):
            err(errors, "E-SOURCE-TEXT", "source.ref 必须是字符串")
        text = source.get("text")
        if not isinstance(text, str) or not text.strip():
            err(errors, "E-SOURCE-TEXT", "source.text 缺失或为空（必须逐字录入来源文本）")
        else:
            src_text = text
    items = doc.get("items")
    if not isinstance(items, list):
        err(errors, "E-CONTRACT-SCHEMA", "items 必须是数组")
        return errors, warnings
    if not items:
        err(errors, "E-NO-ITEMS", "items 为空：至少要有 1 条验收条目")
        return errors, warnings
    src_norm = norm_text(src_text) if src_text is not None else None
    seen = {}
    machine_count = 0
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            err(errors, "E-ITEM-FIELDS", "items[%d] 必须是 JSON 对象" % index)
            continue
        iid = item.get("id")
        where = "items[%d]" % index
        if not isinstance(iid, str) or not iid:
            err(errors, "E-ITEM-FIELDS", "%s：缺少 id 或 id 不是字符串" % where)
        else:
            where = "条目 %s" % iid
            if not ID_RE.match(iid):
                err(errors, "E-ID-FORM", "%s：id 不符合 ^[A-Za-z0-9][A-Za-z0-9_.-]{0,15}$" % where)
            elif iid in seen:
                err(errors, "E-ID-DUP", "%s：id 与 items[%d] 重复" % (where, seen[iid]))
            else:
                seen[iid] = index
        statement = item.get("statement")
        if not isinstance(statement, str) or not statement.strip():
            err(errors, "E-ITEM-FIELDS", "%s：缺少 statement 或为空" % where)
        elif len(statement) > 300:
            err(errors, "E-ITEM-FIELDS", "%s：statement 超过 300 字符（%d）" % (where, len(statement)))
        quote = item.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            err(errors, "E-ITEM-FIELDS", "%s：缺少 quote（来源引文）或为空" % where)
        elif src_norm is not None:
            nq = norm_text(quote).strip()
            if not nq or nq not in src_norm:
                err(errors, "E-QUOTE-NOT-IN-SOURCE",
                    "%s：来源引文不是来源文本的连续子串。引文片段：%s" % (where, q(frag(quote, 30))))
        cls = item.get("class")
        if not isinstance(cls, str) or not cls:
            err(errors, "E-ITEM-FIELDS", "%s：缺少 class" % where)
            cls = None
        elif cls not in ("machine", "attested", "user"):
            err(errors, "E-CLASS", "%s：class 非法（%s），只允许 machine / attested / user" % (where, cls))
            cls = None
        allowed = {"id", "statement", "quote", "class", "blocked"}
        if cls == "machine":
            allowed |= {"command", "cwd", "timeout", "expect"}
        elif cls == "attested":
            allowed |= {"artifact", "evidence_quote", "judgement"}
        elif cls == "user":
            allowed |= {"judgement", "user_confirm"}
        for key in item:
            if key not in allowed:
                warn(warnings, "W-UNKNOWN-FIELD", "%s：未知字段 %s 已忽略" % (where, key))
        if cls == "machine":
            machine_count += 1
            command = item.get("command")
            command_ok = True
            if (not isinstance(command, list)) or not command or any(
                    (not isinstance(a, str)) or a == "" for a in command):
                err(errors, "E-MACHINE-NO-COMMAND",
                    "%s：machine 条目必须有非空的 command 数组（argv 数组，长度 >= 1，元素为非空字符串）" % where)
                command_ok = False
            if command_ok:
                for element in command:
                    for ph in PLACEHOLDER_RE.findall(element):
                        if ph != "${PYTHON}":
                            err(errors, "E-CMD-PLACEHOLDER",
                                "%s：command 里出现未知占位符 %s，只支持 ${PYTHON}" % (where, ph))
                base = os.path.basename(command[0].replace("\\", "/"))
                if base in TRIVIAL_BINS and not any(
                        ("/" in a) or a.lower().endswith((".py", ".json", ".csv", ".md", ".txt")) for a in command[1:]):
                    warn(warnings, "W-TRIVIAL-COMMAND",
                         "%s：命令形似平凡检查（%s）；确认它在真验东西，或改成读产物/真跑检查" % (where, base))
            cwd = item.get("cwd", ".")
            if not isinstance(cwd, str) or not cwd.strip():
                err(errors, "E-ITEM-FIELDS", "%s：cwd 必须是非空字符串" % where)
            else:
                problem = path_problem(cwd, workdir, "cwd")
                if problem:
                    err(errors, problem[0], "%s：%s" % (where, problem[1]))
            timeout = item.get("timeout", DEFAULT_TIMEOUT)
            if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1 or timeout > MAX_TIMEOUT:
                err(errors, "E-TIMEOUT-RANGE",
                    "%s：timeout 必须是 1-%d 的整数，实际：%s" % (where, MAX_TIMEOUT, json.dumps(timeout, ensure_ascii=False)))
            expect = item.get("expect")
            if not isinstance(expect, dict):
                err(errors, "E-ITEM-FIELDS", "%s：machine 条目必须有 expect 对象" % where)
            else:
                validate_expect(expect, where, errors, warnings, workdir, iid)
        elif cls == "attested":
            missing = [k for k in ("artifact", "evidence_quote", "judgement")
                       if (not isinstance(item.get(k), str)) or not item.get(k).strip()]
            if missing:
                err(errors, "E-ATTESTED-FIELDS", "%s：attested 条目缺少字段（%s）" % (where, "、".join(missing)))
            if isinstance(item.get("artifact"), str) and item.get("artifact").strip():
                problem = path_problem(item["artifact"], workdir, "artifact")
                if problem:
                    err(errors, problem[0], "%s：%s" % (where, problem[1]))
            judgement = item.get("judgement")
            if isinstance(judgement, str) and len(judgement) > 200:
                err(errors, "E-ITEM-FIELDS", "%s：judgement 超过 200 字符" % where)
        elif cls == "user":
            judgement = item.get("judgement")
            if not isinstance(judgement, str) or not judgement.strip():
                err(errors, "E-USER-FIELDS", "%s：user 条目缺少 judgement（要用户确认什么）" % where)
            elif len(judgement) > 200:
                err(errors, "E-ITEM-FIELDS", "%s：judgement 超过 200 字符" % where)
            if "user_confirm" in item:
                if mode == "ledger":
                    err(errors, "E-USER-FIELDS",
                        "%s：台账模式的契约不许带 user_confirm，请改用 prove --evidence 提交用户确认原话" % where)
                elif not isinstance(item.get("user_confirm"), str):
                    err(errors, "E-USER-FIELDS", "%s：user_confirm 必须是字符串（用户确认原话）" % where)
        if "blocked" in item:
            if mode == "ledger":
                err(errors, "E-USER-FIELDS",
                    "%s：台账模式的契约不许带 blocked，请改用 prove --evidence 的 block" % where)
            elif (not isinstance(item.get("blocked"), str)) or not item.get("blocked").strip():
                err(errors, "E-USER-FIELDS", "%s：blocked 必须是非空字符串（外部阻塞原因）" % where)
        if isinstance(statement, str) and statement.strip():
            for word in VAGUE_WORDS:
                if word in statement:
                    warn(warnings, "W-VAGUE-WORDING",
                         "%s：陈述含空泛措辞 %s；改成可观测判据，或改判 attested" % (where, word))
                    break
            if isinstance(quote, str) and quote.strip():
                for number in NUM_RE.findall(statement):
                    if number not in quote:
                        warn(warnings, "W-UNSOURCED-NUMBER",
                             "%s：陈述里的数字 %s 未出现在来源引文里；核对是否编造阈值" % (where, number))
                        break
    if machine_count == 0:
        err(errors, "E-NO-MACHINE",
            "没有任何 machine 条目：若一条都不可确定性观测，本环境无法为该交付取得机器证据，应显式拒收并说明")
    if len(items) > 12:
        warn(warnings, "W-MANY-ITEMS", "条目 %d 条 > 12，建议拆分契约" % len(items))
    elif len(items) < 3:
        warn(warnings, "W-FEW-ITEMS", "条目 %d 条 < 3，建议 3-8 条" % len(items))
    return errors, warnings


def canonical_item(item):
    """Normalize an item to its frozen shape (drops unknown fields)."""
    cls = item.get("class")
    out = {"id": item["id"], "statement": item["statement"], "quote": item["quote"], "class": cls}
    if cls == "machine":
        expect = item.get("expect") or {}
        out["command"] = list(item["command"])
        out["cwd"] = item.get("cwd", ".")
        out["timeout"] = item.get("timeout", DEFAULT_TIMEOUT)
        out["expect"] = {
            "exit_code": expect.get("exit_code", 0),
            "stdout_has": list(expect.get("stdout_has") or []),
            "stdout_absent": list(expect.get("stdout_absent") or []),
            "artifacts": list(expect.get("artifacts") or []),
        }
    elif cls == "attested":
        out["artifact"] = item["artifact"]
        out["evidence_quote"] = item["evidence_quote"]
        out["judgement"] = item["judgement"]
    else:
        out["judgement"] = item["judgement"]
    return out


# ---------------------------------------------------------------- execution

def substitute_python(command):
    warning = None
    interpreter = sys.executable or ""
    if not interpreter:
        interpreter = "python"
        warning = "sys.executable 为空，${PYTHON} 退化为 python"
    return [element.replace("${PYTHON}", interpreter) for element in command], warning


def match_view(text):
    """Matching view: LF-normalized, trailing newlines dropped. Never stored, never hashed."""
    return text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")


def pattern_hit(pattern, text):
    view = match_view(text)
    if pattern.startswith("re:"):
        try:
            return re.search(pattern[3:], view) is not None
        except re.error:
            return False
    return pattern in view


def probe_artifacts(expect, workdir):
    out = []
    for rel in (expect.get("artifacts") or []):
        entry = {"path": rel, "exists": False, "bytes": 0, "sha256": ""}
        try:
            path = Path(workdir) / rel
            if path.is_file():
                data = path.read_bytes()
                entry["exists"] = True
                entry["bytes"] = len(data)
                entry["sha256"] = sha256_hex(data)
        except OSError:
            pass
        out.append(entry)
    return out


def build_record(kind, item_id, digest, status=None, category=None, detail=None,
                 observation=None, evidence=None):
    rec = {"kind": kind, "item": item_id, "digest": digest}
    if status is not None:
        rec["status"] = status
    if category is not None:
        rec["category"] = category
    if detail is not None:
        rec["detail"] = detail
    if observation is not None:
        rec["observation"] = observation
    if evidence is not None:
        rec["evidence"] = evidence
    return rec


def run_machine(item, workdir, warnings):
    iid = item.get("id")
    digest = item_digest(item)
    argv, py_warning = substitute_python(item.get("command") or [])
    if py_warning:
        warn(warnings, "W-PYTHON-FALLBACK", "%s：%s" % (iid, py_warning))
    expect = item.get("expect") or {}
    expect_exit = expect.get("exit_code", 0)
    timeout = item.get("timeout", DEFAULT_TIMEOUT)
    if isinstance(timeout, bool) or not isinstance(timeout, int):
        timeout = DEFAULT_TIMEOUT
    rel_cwd = item.get("cwd", ".") or "."
    try:
        abs_cwd = (Path(workdir) / rel_cwd).resolve()
    except OSError:
        abs_cwd = Path(workdir)
    if not abs_cwd.is_dir():
        return build_record("proof", iid, digest, status="rejected", category="command-unavailable",
                            detail="工作目录不存在：%s" % rel_cwd.replace("\\", "/"))
    started = time.time()
    try:
        proc = subprocess.run(
            argv,
            cwd=str(abs_cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            shell=False,
            env=os.environ.copy(),
        )
        rc = proc.returncode
        out_bytes = proc.stdout or b""
        err_bytes = proc.stderr or b""
    except subprocess.TimeoutExpired:
        return build_record("proof", iid, digest, status="rejected", category="command-timeout",
                            detail="超过 %d 秒" % timeout)
    except FileNotFoundError:
        return build_record("proof", iid, digest, status="rejected", category="command-unavailable",
                            detail=os.path.basename(argv[0].replace("\\", "/")))
    except PermissionError:
        return build_record("proof", iid, digest, status="rejected", category="command-unavailable",
                            detail=os.path.basename(argv[0].replace("\\", "/")))
    except OSError:
        return build_record("proof", iid, digest, status="rejected", category="command-unavailable",
                            detail=os.path.basename(argv[0].replace("\\", "/")))
    except Exception as exc:  # never crash on a bad command
        return build_record("proof", iid, digest, status="rejected", category="command-unavailable",
                            detail="%s: %s" % (type(exc).__name__, exc))
    duration_ms = int((time.time() - started) * 1000)
    out_text = out_bytes.decode("utf-8", errors="replace")
    err_text = err_bytes.decode("utf-8", errors="replace")
    artifacts_obs = probe_artifacts(expect, workdir)
    observation = {
        "argv": argv,
        "cwd": rel_cwd.replace("\\", "/"),
        "exit_code": rc,
        "expect_exit_code": expect_exit,
        "timeout_seconds": timeout,
        "duration_ms": duration_ms,
        "stdout_bytes": len(out_bytes),
        "stdout_sha256": sha256_hex(out_bytes),
        "stdout_head": out_text[:OUT_HEAD_CHARS],
        "stderr_bytes": len(err_bytes),
        "stderr_sha256": sha256_hex(err_bytes),
        "stderr_head": err_text[:OUT_HEAD_CHARS],
        "artifacts": artifacts_obs,
    }
    ok, category, detail = eval_expect(item, rc, out_text, artifacts_obs)
    if ok:
        return build_record("proof", iid, digest, status="accepted", observation=observation)
    return build_record("proof", iid, digest, status="rejected", category=category, detail=detail,
                        observation=observation)


def eval_expect(item, rc, out_text, artifacts_obs):
    expect = item.get("expect") or {}
    expect_exit = expect.get("exit_code", 0)
    if rc != expect_exit:
        return False, "exit-code-mismatch", "exit %s，期望 %s" % (rc, expect_exit)
    for entry in artifacts_obs:
        if not entry.get("exists"):
            return False, "observation-unmet", "未产出产物 %s" % entry["path"]
    view = match_view(out_text)
    for pattern in (expect.get("stdout_has") or []):
        if not pattern_hit(pattern, view):
            return False, "observation-unmet", "stdout 未命中 %s" % q(pattern)
    for pattern in (expect.get("stdout_absent") or []):
        if pattern_hit(pattern, view):
            return False, "observation-unmet", "stdout 出现 %s" % q(pattern)
    return True, None, None


def check_attest(item, workdir, warnings):
    iid = item.get("id")
    digest = item_digest(item)
    artifact = item.get("artifact", "")
    quote = item.get("evidence_quote", "")
    path = Path(workdir) / artifact
    text, problem = read_text_of(path, artifact)
    if problem:
        warn(warnings, "W-ARTIFACT", "%s：%s；已按拒收处理，改用 machine 观测或 user 确认" % (iid, problem))
        return build_record("proof", iid, digest, status="rejected", category="quote-not-found",
                            detail=problem)
    location = locate(quote, text)
    if location is None:
        return build_record("proof", iid, digest, status="rejected", category="quote-not-found",
                            detail="引文片段：%s" % frag(quote, FRAG_DETAIL))
    try:
        data = path.read_bytes()
    except OSError:
        data = b""
    evidence = {
        "artifact": artifact,
        "sha256": sha256_hex(data),
        "bytes": len(data),
        "evidence_quote": quote,
        "judgement": item.get("judgement", ""),
        "line": location["line"],
    }
    return build_record("proof", iid, digest, status="accepted", evidence=evidence)


def collect_receipt_records(contract, workdir, warnings):
    records = []
    for item in contract.get("items") or []:
        cls = item.get("class")
        iid = item.get("id")
        rec = None
        if cls == "machine":
            rec = run_machine(item, workdir, warnings)
        elif cls == "attested":
            rec = check_attest(item, workdir, warnings)
        elif cls == "user":
            said = item.get("user_confirm")
            if isinstance(said, str) and said.strip():
                rec = build_record("proof", iid, item_digest(item), status="accepted",
                                   evidence={"said": said})
        blocked = item.get("blocked")
        if isinstance(blocked, str) and blocked.strip():
            if rec is not None:
                warn(warnings, "W-BLOCK-IGNORED",
                     "%s：本次已产出取证结果，blocked 被忽略（已产生的失败证据不会被外部阻塞覆盖）" % iid)
            else:
                rec = build_record("block", iid, item_digest(item), status="blocked",
                                   evidence={"reason": blocked})
        if rec is not None:
            records.append(rec)
    return records


# --------------------------------------------------------------- adjudication

def current_sha(path):
    try:
        if path.is_file():
            return sha256_hex(path.read_bytes())
    except OSError:
        return None
    return None


def machine_summary(item, observation):
    expect = item.get("expect") or {}
    parts = ["exit %s" % observation.get("exit_code")]
    hits = expect.get("stdout_has") or []
    if hits:
        parts.append("stdout 命中 %s" % q(hits[0]))
    else:
        absent = expect.get("stdout_absent") or []
        if absent:
            parts.append("stdout 未出现 %s" % q(absent[0]))
    for entry in (observation.get("artifacts") or []):
        if entry.get("exists"):
            parts.append("产物 %s #%s %s B" % (entry.get("path"), (entry.get("sha256") or "")[:8],
                                              entry.get("bytes")))
    return "\uff1b".join(parts)


def rejected_summary(category, rec, item):
    observation = rec.get("observation") or {}
    detail = rec.get("detail") or ""
    if category == "exit-code-mismatch":
        return "exit %s（期望 %s）" % (observation.get("exit_code"), observation.get("expect_exit_code"))
    if category == "command-timeout":
        return "超时 %ss" % item.get("timeout", DEFAULT_TIMEOUT)
    if category == "command-unavailable":
        return "命令不可执行：%s" % frag(detail, CELL_CLIP)
    if category == "observation-unmet":
        return "未达成：%s" % frag(detail, CELL_CLIP)
    if category == "quote-not-found":
        quote = item.get("evidence_quote") or (rec.get("evidence") or {}).get("evidence_quote") or ""
        return "引文未定位：%s" % frag(quote if quote else detail, CELL_CLIP)
    return frag(detail, CELL_CLIP)


def acceptance_summary(rec, item):
    """Display string for a freshly produced record (used by prove)."""
    if rec.get("kind") == "block":
        return "外部阻塞：%s" % frag((rec.get("evidence") or {}).get("reason", ""), CELL_CLIP)
    if rec.get("status") == "rejected":
        return rejected_summary(rec.get("category") or "observation-unmet", rec, item)
    cls = item.get("class")
    if cls == "machine":
        return machine_summary(item, rec.get("observation") or {})
    if cls == "attested":
        evidence = rec.get("evidence") or {}
        return "引文 @第 %s 行：%s" % (evidence.get("line"), frag(evidence.get("evidence_quote", ""), CELL_CLIP))
    evidence = rec.get("evidence") or {}
    return "用户确认：%s" % frag(evidence.get("said", ""), CELL_CLIP)


def adjudicate_item(item, rec, workdir, has_freeze):
    cls = item.get("class")
    computed = item_digest(item)
    stored = item.get("digest")
    if has_freeze and stored and stored != computed:
        old8, new8 = str(stored)[:8], computed[:8]
        return {"status": "stale", "category": "item-revised",
                "detail": "条目摘要 %s \u2192 %s" % (old8, new8),
                "summary": "条目已修订：旧证据绑定 %s" % old8}
    if rec is None:
        if cls == "user":
            return {"status": "awaiting-user", "category": "awaiting-user",
                    "detail": "待确认：%s" % clean(item.get("judgement", "")),
                    "summary": "待确认：%s" % frag(item.get("judgement", ""), CELL_CLIP)}
        return {"status": "unverified", "category": "no-evidence", "detail": "", "summary": "无证据"}
    rec_digest = rec.get("digest") or ""
    if rec_digest and rec_digest != computed:
        old8, new8 = rec_digest[:8], computed[:8]
        return {"status": "stale", "category": "item-revised",
                "detail": "条目摘要 %s \u2192 %s" % (old8, new8),
                "summary": "条目已修订：旧证据绑定 %s" % old8}
    if rec.get("kind") == "block":
        reason = (rec.get("evidence") or {}).get("reason", "")
        return {"status": "blocked-external", "category": "external-blocked",
                "detail": "原因：%s" % clean(reason),
                "summary": "外部阻塞：%s" % frag(reason, CELL_CLIP)}
    if rec.get("status") == "rejected":
        category = rec.get("category") or "observation-unmet"
        if category not in CATEGORIES:
            category = "observation-unmet"
        return {"status": "rejected", "category": category, "detail": rec.get("detail") or "",
                "summary": rejected_summary(category, rec, item)}
    observation = rec.get("observation") or {}
    evidence = rec.get("evidence") or {}
    if rec.get("kind") == "proof" and cls == "machine":
        for entry in (observation.get("artifacts") or []):
            if not entry.get("exists"):
                continue
            path = Path(workdir) / entry["path"]
            sha_now = current_sha(path)
            if sha_now is None:
                return {"status": "stale", "category": "artifact-changed",
                        "detail": "产物 %s 已缺失" % entry["path"],
                        "summary": "产物已缺失：%s" % entry["path"]}
            if sha_now != entry.get("sha256"):
                return {"status": "stale", "category": "artifact-changed",
                        "detail": "产物 %s 哈希已变" % entry["path"],
                        "summary": "产物已变更：%s #%s \u2192 #%s" % (
                            entry["path"], (entry.get("sha256") or "")[:8], sha_now[:8])}
    if rec.get("kind") == "proof" and cls == "attested":
        artifact = evidence.get("artifact", "")
        path = Path(workdir) / artifact
        sha_now = current_sha(path)
        if sha_now is None:
            return {"status": "stale", "category": "artifact-changed",
                    "detail": "产物 %s 已缺失" % artifact,
                    "summary": "产物已缺失：%s" % artifact}
        if sha_now != evidence.get("sha256"):
            return {"status": "stale", "category": "artifact-changed",
                    "detail": "产物 %s 哈希已变" % artifact,
                    "summary": "产物已变更：%s #%s \u2192 #%s" % (
                        artifact, (evidence.get("sha256") or "")[:8], sha_now[:8])}
        text, problem = read_text_of(path, artifact)
        if problem or locate(evidence.get("evidence_quote", ""), text or "") is None:
            return {"status": "rejected", "category": "quote-not-found",
                    "detail": "引文片段：%s" % frag(evidence.get("evidence_quote", ""), FRAG_DETAIL),
                    "summary": "引文未定位：%s" % frag(evidence.get("evidence_quote", ""), CELL_CLIP)}
        return {"status": "verified", "category": None, "detail": "",
                "summary": "引文 @第 %s 行：%s" % (evidence.get("line"),
                                                  frag(evidence.get("evidence_quote", ""), CELL_CLIP))}
    if rec.get("kind") == "proof" and cls == "user":
        return {"status": "verified", "category": None, "detail": "",
                "summary": "用户确认：%s" % frag(evidence.get("said", ""), CELL_CLIP)}
    return {"status": "verified", "category": None, "detail": "", "summary": machine_summary(item, observation)}


def adjudicate(contract, records, workdir, has_freeze):
    by_item = {}
    for rec in records:
        if not isinstance(rec, dict):
            continue
        iid = rec.get("item")
        if iid:
            by_item.setdefault(iid, []).append(rec)
    rows = []
    for item in contract.get("items") or []:
        iid = item.get("id")
        stack = by_item.get(iid) or []
        rec = stack[-1] if stack else None
        row = adjudicate_item(item, rec, workdir, has_freeze)
        row["id"] = iid
        row["statement"] = item.get("statement", "")
        row["class"] = item.get("class", "")
        rows.append(row)
    return rows


def count_rows(rows):
    counts = {"total": len(rows), "machine": 0, "attested": 0, "user": 0,
              "unverified": 0, "stale": 0, "rejected": 0, "awaiting": 0, "blocked": 0}
    for row in rows:
        status = row.get("status")
        if status == "verified":
            cls = row.get("class")
            if cls in ("machine", "attested", "user"):
                counts[cls] += 1
        elif status == "unverified":
            counts["unverified"] += 1
        elif status == "stale":
            counts["stale"] += 1
        elif status == "rejected":
            counts["rejected"] += 1
        elif status == "awaiting-user":
            counts["awaiting"] += 1
        elif status == "blocked-external":
            counts["blocked"] += 1
    return counts


def all_verified(rows):
    return bool(rows) and all(row.get("status") == "verified" for row in rows)


def build_gaps(rows, integrity_issues=None):
    if integrity_issues:
        return [{"id": "台账", "category": "ledger-integrity", "detail": detail,
                 "order": (-1, index, 0)} for index, detail in enumerate(integrity_issues)]
    bucket_rank = {"阻塞": 1, "待补证": 2, "待确认": 3, "外部阻塞": 4}
    gaps = []
    for index, row in enumerate(rows):
        if row.get("status") == "verified":
            continue
        category = row.get("category") or "no-evidence"
        if category not in CATEGORIES:
            category = "no-evidence"
        rank = bucket_rank[CATEGORIES[category]["bucket"]]
        gaps.append({"id": row.get("id"), "category": category, "detail": row.get("detail") or "",
                     "order": (rank, CATEGORY_ORDER.index(category), index)})
    gaps.sort(key=lambda g: g["order"])
    return gaps


def counts_line(counts):
    return ("计数：条目 %d ｜ 机器验证 %d ｜ 判读验证 %d ｜ 用户确认 %d ｜ 未验证 %d ｜ 失效 %d ｜ "
            "被拒 %d ｜ 待确认 %d ｜ 外部阻塞 %d") % (
        counts["total"], counts["machine"], counts["attested"], counts["user"], counts["unverified"],
        counts["stale"], counts["rejected"], counts["awaiting"], counts["blocked"])


def render_receipt(contract, rows, mode, integrity_issues=None):
    mode_label = "回执（轻量）" if mode == "receipt" else "台账"
    if mode == "receipt":
        contract_label = "未冻结（回执模式）"
        footer_note = ("轻量回执：未留档、未防篡改；需留档或跨回合复核请走台账模式；"
                       "本回执只声明出具时刻的状态，不保证发现所有缺陷")
    else:
        contract_label = "v%s" % contract.get("version", 1)
        footer_note = "本回执只声明出具时刻的状态，不保证发现所有缺陷"
    if integrity_issues:
        verdict_line = "未通过（台账完整性校验失败）。不得宣称完成。"
        counts = count_rows([])
        count_block = [counts_line(counts), "计数不可用：台账完整性校验未通过"]
        rows = [{"id": item.get("id"), "statement": item.get("statement", ""),
                 "class": item.get("class", ""), "status": "", "category": None,
                 "detail": "", "summary": "\u2014"} for item in (contract.get("items") or [])]
        status_label = "未裁决"
    else:
        counts = count_rows(rows)
        verdict = all_verified(rows)
        remaining = counts["total"] - counts["machine"] - counts["attested"] - counts["user"]
        if verdict:
            verdict_line = "通过（%d/%d 条达成）" % (counts["total"], counts["total"])
        else:
            buckets = [("阻塞", counts["rejected"]), ("待补证", counts["unverified"] + counts["stale"]),
                       ("待确认", counts["awaiting"]), ("外部阻塞", counts["blocked"])]
            summary = "、".join("%s %d" % (name, value) for name, value in buckets if value > 0)
            verdict_line = "未通过（剩余 %d 项未达成：%s）。不得宣称完成。" % (remaining, summary)
        count_block = [counts_line(counts)]
        status_label = None
    blocks = [["模式：%s｜结论：%s" % (mode_label, verdict_line)], count_block]
    table = ["| id | 陈述 | 类别 | 状态 | 证据摘要 |", "| --- | --- | --- | --- | --- |"]
    for row in rows:
        label = status_label or STATUS_LABELS.get(row.get("status"), row.get("status") or "")
        table.append("| %s | %s | %s | %s | %s |" % (
            cell_text(row.get("id", ""), 40),
            cell_text(row.get("statement", ""), 300),
            CLASS_LABELS.get(row.get("class"), row.get("class") or ""),
            label,
            cell_text(row.get("summary", ""), SUMMARY_CLIP)))
    blocks.append(table)
    gaps = build_gaps(rows, integrity_issues)
    if gaps:
        lines = ["缺口清单（阻塞 \u2192 待补证 \u2192 待确认 \u2192 外部阻塞）："]
        for index, gap in enumerate(gaps, 1):
            info = CATEGORIES[gap["category"]]
            line = "%d. %s ｜ %s ｜ %s" % (index, gap["id"], info["label"], info["fix"])
            if gap["detail"]:
                line += "（详情：%s）" % clean(gap["detail"])
            lines.append(line)
        blocks.append(lines)
    notes = []
    if not integrity_issues:
        if verdict:
            if counts["attested"] > 0:
                ids = [r["id"] for r in rows if r.get("status") == "verified" and r.get("class") == "attested"]
                notes.append("警示：其中 %d 条为判读验证、非机器验证（%s）。" % (len(ids), ", ".join(ids)))
            if counts["user"] > 0:
                ids = [r["id"] for r in rows if r.get("status") == "verified" and r.get("class") == "user"]
                notes.append("说明：其中 %d 条由用户确认（%s）；外部状态未由本技能核实（本技能不联网）。"
                             % (len(ids), ", ".join(ids)))
        elif any(r.get("class") == "user" for r in rows) or counts["blocked"] > 0:
            notes.append("说明：本回执涉及外部状态，本技能未联网、未核实外部事实。")
    if notes:
        blocks.append(notes)
    blocks.append(["页脚：工具 yanzhen %s ｜ 契约版本 %s ｜ 模式 %s ｜ %s"
                   % (TOOL_VERSION, contract_label, mode_label, footer_note)])
    text = "\n\n".join("\n".join(block) for block in blocks) + "\n"
    if integrity_issues or not all_verified(rows):
        text = fold_banned(text)
    return text


def describe_mode(item):
    cls = item.get("class")
    if cls == "machine":
        expect = item.get("expect") or {}
        parts = ["exit %s" % expect.get("exit_code", 0)]
        for pattern in (expect.get("stdout_has") or []):
            parts.append("stdout 命中 %s" % q(pattern))
        for pattern in (expect.get("stdout_absent") or []):
            parts.append("stdout 不得出现 %s" % q(pattern))
        for rel in (expect.get("artifacts") or []):
            parts.append("产物 %s" % rel)
        return "\uff1b".join(parts)
    if cls == "attested":
        return "看 %s：%s" % (item.get("artifact", ""), item.get("judgement", ""))
    return "待用户确认：%s" % item.get("judgement", "")


def render_item_table(contract):
    lines = ["| id | 陈述 | 类别 | 观测或判读方式 | 来源引文 |", "| --- | --- | --- | --- | --- |"]
    for item in (contract.get("items") or []):
        lines.append("| %s | %s | %s | %s | %s |" % (
            cell_text(item.get("id", ""), 40),
            cell_text(item.get("statement", ""), 300),
            CLASS_LABELS.get(item.get("class"), item.get("class") or ""),
            cell_text(describe_mode(item), MODE_CLIP),
            cell_text(item.get("quote", ""), 120)))
    return "\n".join(lines)


def input_error_block(errors, headline=None):
    lines = ["输入错误（INPUT-ERROR），未产生回执。"]
    if headline:
        lines.append(headline)
    for entry in errors:
        lines.append("- [%s] %s" % (entry["code"], entry["msg"]))
    return "\n".join(lines) + "\n"


def print_input_error(errors, headline=None):
    sys.stdout.write(input_error_block(errors, headline))


# ------------------------------------------------------------------ ledger

def resolve_workdir(value):
    raw = value if value else os.getcwd()
    try:
        path = Path(raw).resolve()
    except OSError:
        return None
    if not path.is_dir():
        return None
    return path


def resolve_state_dir(value, workdir):
    if value:
        path = Path(value)
        if not path.is_absolute():
            path = Path(workdir) / path
        return path.resolve()
    return (Path(workdir) / ".yanzhen").resolve()


def read_json_file(path):
    raw = path.read_bytes().decode("utf-8-sig")
    return json.loads(raw)


def read_ledger(path):
    records = []
    issues = []
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return [], ["第 0 行：台账文件读不到或不是 UTF-8 文本"]
    for lineno, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            records.append(None)
            issues.append("第 %d 行：记录不合法（不是合法 JSON）" % lineno)
            continue
        if not isinstance(obj, dict):
            records.append(None)
            issues.append("第 %d 行：记录不合法（不是 JSON 对象）" % lineno)
            continue
        records.append(obj)
    return records, issues


def verify_chain(records, issues, state, contract):
    if not isinstance(state, dict) or not isinstance(contract, dict):
        return list(issues) + ["第 0 行：状态文件结构损坏，无法校验链"]
    problems = list(issues)
    prev = GENESIS_HASH
    for index, rec in enumerate(records, 1):
        if rec is None:
            prev = None
            continue
        missing = [k for k in ("seq", "kind", "at", "contract_version", "prev_hash", "hash") if k not in rec]
        if missing:
            problems.append("第 %d 行：记录不合法（缺少字段 %s）" % (index, "、".join(missing)))
            prev = rec.get("hash")
            continue
        if rec.get("seq") != index:
            problems.append("第 %d 行：序号断裂（期望 %d，实际 %s）" % (index, index, rec.get("seq")))
        if prev is not None and rec.get("prev_hash") != prev:
            problems.append("第 %d 行：哈希链断裂" % index)
        if rec.get("hash") != record_hash(rec):
            problems.append("第 %d 行：内容被改动" % index)
        prev = rec.get("hash")
    if records and records[0] is not None and records[0].get("kind") != "genesis":
        problems.append("第 1 行：首条记录不是 genesis")
    last = None
    for rec in reversed(records):
        if rec is not None:
            last = rec
            break
    if last is None:
        problems.append("第 0 行：台账没有任何记录")
        return problems
    if state.get("ledger_seq") != last.get("seq") or state.get("ledger_head") != last.get("hash"):
        problems.append("第 %d 行：末尾记录被截断或追加（state.json 记第 %s 行，台账实为第 %d 行）"
                        % (len(records), state.get("ledger_seq"), len(records)))
    version = contract.get("version")
    if state.get("contract_version") != version or last.get("contract_version") != version:
        problems.append("第 %d 行：契约版本与台账不符（contract.json 记 v%s，末条记录记 v%s）"
                        % (len(records), version, last.get("contract_version")))
    return problems


def print_integrity_block(problems, action):
    lines = ["台账完整性校验失败：%d 项" % len(problems)]
    for problem in problems:
        lines.append("- %s" % problem)
    lines.append(action)
    sys.stdout.write("\n".join(lines) + "\n")


def chained_record(payload, seq, at, contract_version, prev_hash):
    rec = {"seq": seq, "kind": payload["kind"], "at": at, "contract_version": contract_version,
           "item": payload.get("item"), "digest": payload.get("digest")}
    for key in ("status", "category", "detail", "observation", "evidence"):
        if key in payload:
            rec[key] = payload[key]
    rec["prev_hash"] = prev_hash
    rec["hash"] = record_hash(rec)
    return rec


def ledger_line(rec):
    return json.dumps(rec, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"


def state_object(contract_version, seq, head):
    return {"schema": STATE_SCHEMA, "contract_version": contract_version,
            "ledger_seq": seq, "ledger_head": head}


ITEM_CLASSES = ("machine", "attested", "user")
STATE_FIX_HINT = "（修法：从备份恢复状态目录，或按现行契约重新立约）"


def json_kind(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "布尔值"
    if isinstance(value, dict):
        return "对象"
    if isinstance(value, list):
        return "数组"
    if isinstance(value, str):
        return "字符串"
    if isinstance(value, (int, float)):
        return "数字"
    return type(value).__name__


def contract_structure_problem(contract):
    """Type-level check of a frozen contract.json. None means the shape is usable."""
    if not isinstance(contract, dict):
        return "顶层不是对象，而是%s" % json_kind(contract)
    items = contract.get("items")
    if not isinstance(items, list):
        return "items 不是数组，而是%s" % json_kind(items)
    if not items:
        return "items 是空数组（台账里至少要有一条条目）"
    for index, item in enumerate(items, 1):
        if not isinstance(item, dict):
            return "items 第 %d 个元素不是对象，而是%s" % (index, json_kind(item))
        iid = item.get("id")
        if not isinstance(iid, str) or not iid.strip():
            return "items 第 %d 个元素缺少非空字符串 id" % index
        if item.get("class") not in ITEM_CLASSES:
            return "条目 %s 的 class 不在 machine / attested / user 里" % iid
    if not isinstance(contract.get("version", 1), int) or isinstance(contract.get("version", 1), bool):
        return "version 不是整数"
    return None


def state_structure_problem(state):
    """Type-level check of state.json. Values may still be wrong; that is an integrity matter."""
    if not isinstance(state, dict):
        return "顶层不是对象，而是%s" % json_kind(state)
    if state.get("schema") != STATE_SCHEMA:
        return "schema 不是 %s" % STATE_SCHEMA
    seq = state.get("ledger_seq")
    if isinstance(seq, bool) or not isinstance(seq, int):
        return "ledger_seq 不是整数，而是%s" % json_kind(seq)
    if not isinstance(state.get("ledger_head"), str):
        return "ledger_head 不是字符串，而是%s" % json_kind(state.get("ledger_head"))
    version = state.get("contract_version")
    if isinstance(version, bool) or not isinstance(version, int):
        return "contract_version 不是整数，而是%s" % json_kind(version)
    return None


def load_frozen(workdir, state_dir):
    """Load contract + ledger + state for prove/judge/revise.

    Returns (contract, records, state, problems, input_error).
    Type-level damage in contract.json / state.json is an INPUT-ERROR (exit 2);
    value-level tampering stays an integrity failure (exit 1) in problems.
    """
    contract_path = state_dir / "contract.json"
    if not contract_path.exists():
        return None, None, None, None, {"code": "E-NOT-FROZEN",
                                        "msg": "状态目录 %s 里没有 contract.json；先跑 freeze"
                                               % rel_display(state_dir, workdir)}
    try:
        contract = read_json_file(contract_path)
    except (OSError, ValueError) as exc:
        return None, None, None, None, {"code": "E-STATE-CORRUPT",
                                        "msg": "contract.json 无法解析（%s）" % exc}
    reason = contract_structure_problem(contract)
    if reason:
        return None, None, None, None, {"code": "E-STATE-CORRUPT",
                                        "msg": "contract.json 结构损坏：%s%s" % (reason, STATE_FIX_HINT)}
    ledger_path = state_dir / "ledger.jsonl"
    state_path = state_dir / "state.json"
    if not ledger_path.exists() or not state_path.exists():
        return None, None, None, None, {"code": "E-STATE-CORRUPT",
                                        "msg": "状态目录缺 ledger.jsonl 或 state.json：%s"
                                               % rel_display(state_dir, workdir)}
    try:
        state = read_json_file(state_path)
    except (OSError, ValueError) as exc:
        return None, None, None, None, {"code": "E-STATE-CORRUPT",
                                        "msg": "state.json 无法解析（%s）" % exc}
    reason = state_structure_problem(state)
    if reason:
        return None, None, None, None, {"code": "E-STATE-CORRUPT",
                                        "msg": "state.json 结构损坏：%s%s" % (reason, STATE_FIX_HINT)}
    records, issues = read_ledger(ledger_path)
    problems = verify_chain(records, issues, state, contract)
    return contract, records, state, problems, None


# ----------------------------------------------------------------- commands

def cmd_receipt(args):
    workdir = resolve_workdir(args.workdir)
    if workdir is None:
        print_input_error([{"code": "E-ARGS", "msg": "--workdir 不存在或不是目录：%s" % args.workdir}])
        return EXIT_INPUT
    doc, read_error = load_contract(args.contract)
    if read_error:
        print_input_error([read_error])
        return EXIT_INPUT
    errors, warnings = validate_contract(doc, "receipt", workdir)
    if errors:
        emit_warnings(warnings)
        print_input_error(errors, "契约校验失败：%d 项" % len(errors))
        return EXIT_INPUT
    emit_warnings(warnings)
    warnings_live = []
    records = collect_receipt_records(doc, workdir, warnings_live)
    emit_warnings(warnings_live)
    rows = adjudicate(doc, records, workdir, has_freeze=False)
    if getattr(args, "show_items", False):
        sys.stdout.write(render_item_table(doc) + "\n\n")
    sys.stdout.write(render_receipt(doc, rows, "receipt"))
    return EXIT_OK if all_verified(rows) else EXIT_BLOCKED


def cmd_freeze(args):
    workdir = resolve_workdir(args.workdir)
    if workdir is None:
        print_input_error([{"code": "E-ARGS", "msg": "--workdir 不存在或不是目录：%s" % args.workdir}])
        return EXIT_INPUT
    state_dir = resolve_state_dir(args.state_dir, workdir)
    doc, read_error = load_contract(args.contract)
    if read_error:
        print_input_error([read_error])
        return EXIT_INPUT
    errors, warnings = validate_contract(doc, "ledger", workdir)
    emit_warnings(warnings)
    if errors:
        print_input_error(errors, "契约校验失败：%d 项" % len(errors))
        return EXIT_INPUT
    contract_path = state_dir / "contract.json"
    created_dir = False
    if contract_path.exists():
        print_input_error([{"code": "E-ALREADY-FROZEN",
                            "msg": "已存在 %s；改动请用 revise，要重建请换目录或自行归档"
                                   % rel_display(contract_path, workdir)}])
        return EXIT_INPUT
    try:
        if not state_dir.exists():
            state_dir.mkdir(parents=True, exist_ok=True)
            created_dir = True
    except OSError as exc:
        print_input_error([{"code": "E-STATE-CORRUPT", "msg": "状态目录无法创建：%s" % exc}])
        return EXIT_INPUT
    items = []
    for raw_item in doc["items"]:
        item = canonical_item(raw_item)
        item["digest"] = item_digest(item)
        items.append(item)
    source = doc["source"]
    frozen = {
        "schema": CONTRACT_SCHEMA,
        "version": 1,
        "frozen_at": utc_now(),
        "source": {"kind": source.get("kind"), "ref": source.get("ref", "") or "", "text": source["text"]},
        "items": items,
    }
    ledger_path = state_dir / "ledger.jsonl"
    state_path = state_dir / "state.json"
    try:
        write_text_file(contract_path, dump_json(frozen))
        genesis = chained_record({"kind": "genesis", "item": None}, 1, utc_now(), 1, GENESIS_HASH)
        write_text_file(ledger_path, ledger_line(genesis))
        write_text_file(state_path, dump_json(state_object(1, 1, genesis["hash"])))
    except OSError as exc:
        for path in (contract_path, ledger_path, state_path):
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass
        if created_dir:
            try:
                state_dir.rmdir()
            except OSError:
                pass
        print_input_error([{"code": "E-STATE-CORRUPT", "msg": "写入状态目录失败：%s" % exc}])
        return EXIT_INPUT
    counts = {"machine": 0, "attested": 0, "user": 0}
    for item in items:
        counts[item["class"]] += 1
    sys.stdout.write(render_item_table(frozen) + "\n\n")
    sys.stdout.write("已冻结：契约 v1，条目 %d（机器验证 %d / 判读验证 %d / 用户确认 %d）\n"
                     % (len(items), counts["machine"], counts["attested"], counts["user"]))
    return EXIT_OK


def load_evidence(spec, contract):
    """Parse and validate the evidence file for prove. Returns (doc, error_messages)."""
    if spec == "-":
        try:
            raw = sys.stdin.buffer.read()
        except Exception:
            return None, ["证据文件无法从标准输入读取"]
    else:
        try:
            raw = Path(spec).read_bytes()
        except OSError as exc:
            return None, ["证据文件读不到：%s（%s）" % (display_path(spec), exc.strerror or exc)]
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, ["证据文件不是合法 JSON（%s）" % exc]
    if not isinstance(doc, dict):
        return None, ["证据文件顶层必须是 JSON 对象"]
    allowed = {"schema", "attest", "user", "block"}
    problems = []
    for key in doc:
        if key not in allowed:
            problems.append("证据文件出现未知顶层键 %s" % key)
    if doc.get("schema") != EVIDENCE_SCHEMA:
        problems.append("证据文件 schema 必须等于 %s" % EVIDENCE_SCHEMA)
    classes = {item["id"]: item.get("class") for item in (contract.get("items") or [])}
    out = {"attest": [], "user": {}, "block": {}}
    attest = doc.get("attest", [])
    if not isinstance(attest, list) or any(not isinstance(x, str) for x in attest):
        problems.append("attest 必须是条目 id 的字符串数组")
    else:
        for iid in attest:
            if iid not in classes:
                problems.append("attest 里的 %s 不在契约里" % iid)
            elif classes[iid] != "attested":
                problems.append("attest 里的 %s 不是 attested 条目（class=%s）" % (iid, classes[iid]))
            else:
                out["attest"].append(iid)
    users = doc.get("user", [])
    if not isinstance(users, list):
        problems.append("user 必须是数组")
    else:
        for entry in users:
            if not isinstance(entry, dict):
                problems.append("user 数组的元素必须是对象")
                continue
            iid = entry.get("id")
            said = entry.get("said")
            if not isinstance(iid, str) or iid not in classes:
                problems.append("user 里的 id 不在契约里：%s" % json.dumps(iid, ensure_ascii=False))
                continue
            if classes[iid] != "user":
                problems.append("user 里的 %s 不是 user 条目（class=%s）" % (iid, classes[iid]))
                continue
            if not isinstance(said, str) or not said.strip():
                problems.append("user 里的 %s 缺少 said（用户确认原话）" % iid)
                continue
            out["user"][iid] = said
    blocks = doc.get("block", [])
    if not isinstance(blocks, list):
        problems.append("block 必须是数组")
    else:
        for entry in blocks:
            if not isinstance(entry, dict):
                problems.append("block 数组的元素必须是对象")
                continue
            iid = entry.get("id")
            reason = entry.get("reason")
            if not isinstance(iid, str) or iid not in classes:
                problems.append("block 里的 id 不在契约里：%s" % json.dumps(iid, ensure_ascii=False))
                continue
            if not isinstance(reason, str) or not reason.strip():
                problems.append("block 里的 %s 缺少 reason（外部阻塞原因）" % iid)
                continue
            out["block"][iid] = reason
    if problems:
        return None, problems
    return out, None


def cmd_prove(args):
    workdir = resolve_workdir(args.workdir)
    if workdir is None:
        print_input_error([{"code": "E-ARGS", "msg": "--workdir 不存在或不是目录：%s" % args.workdir}])
        return EXIT_INPUT
    state_dir = resolve_state_dir(args.state_dir, workdir)
    contract, records, state, problems, input_error = load_frozen(workdir, state_dir)
    if input_error:
        print_input_error([input_error])
        return EXIT_INPUT
    if problems:
        print_integrity_block(problems, "未追加任何记录；先修复或从备份恢复台账。")
        return EXIT_BLOCKED
    only = list(args.only or [])
    item_ids = [item["id"] for item in contract.get("items") or []]
    for iid in only:
        if iid not in item_ids:
            print_input_error([{"code": "E-UNKNOWN-ITEM", "msg": "--only 的 %s 不在契约里" % iid}])
            return EXIT_INPUT
    evidence = {"attest": [], "user": {}, "block": {}}
    if args.evidence:
        evidence, evidence_problems = load_evidence(args.evidence, contract)
        if evidence_problems:
            print_input_error([{"code": "E-EVIDENCE-JSON", "msg": msg} for msg in evidence_problems])
            return EXIT_INPUT
    warnings = []
    only_set = set(only)
    ledger_path = state_dir / "ledger.jsonl"
    seq_next = int(state.get("ledger_seq") or len(records)) + 1
    prev_hash = state.get("ledger_head") or GENESIS_HASH
    version = contract.get("version", 1)
    lines = []
    appended = 0
    accepted = 0
    rejected = 0
    skipped = 0
    for item in contract.get("items") or []:
        iid = item["id"]
        if only_set and iid not in only_set:
            lines.append("| %s | %s | 未处理 | 被 --only 排除 |" % (iid, CLASS_LABELS.get(item["class"], item["class"])))
            skipped += 1
            continue
        payload = None
        if item["class"] == "machine":
            payload = run_machine(item, workdir, warnings)
        elif item["class"] == "attested":
            if iid in evidence["attest"]:
                payload = check_attest(item, workdir, warnings)
        else:
            if iid in evidence["user"]:
                payload = build_record("proof", iid, item.get("digest") or item_digest(item),
                                       status="accepted", evidence={"said": evidence["user"][iid]})
        block_reason = evidence["block"].get(iid)
        if block_reason is not None:
            if payload is not None:
                warn(warnings, "W-BLOCK-IGNORED",
                     "%s：本次已产出取证结果，block 被忽略（已产生的失败证据不会被外部阻塞覆盖）" % iid)
            else:
                payload = build_record("block", iid, item.get("digest") or item_digest(item),
                                       status="blocked", evidence={"reason": block_reason})
        if payload is None:
            lines.append("| %s | %s | 未处理 | 本次无提交 |" % (iid, CLASS_LABELS.get(item["class"], item["class"])))
            skipped += 1
            continue
        if "digest" not in payload or not payload.get("digest"):
            payload["digest"] = item.get("digest") or item_digest(item)
        rec = chained_record(payload, seq_next, utc_now(), version, prev_hash)
        append_text_file(ledger_path, ledger_line(rec))
        seq_next += 1
        prev_hash = rec["hash"]
        appended += 1
        if payload.get("status") == "rejected":
            rejected += 1
            verdict = "被拒"
        else:
            accepted += 1
            verdict = "已记录"
        lines.append("| %s | %s | %s | %s |" % (
            iid, CLASS_LABELS.get(item["class"], item["class"]), verdict,
            cell_text(acceptance_summary(payload, item), MODE_CLIP)))
    if appended:
        write_text_file(state_dir / "state.json", dump_json(state_object(version, seq_next - 1, prev_hash)))
    emit_warnings(warnings)
    table = ["| id | 类别 | 结果 | 说明 |", "| --- | --- | --- | --- |"] + lines
    sys.stdout.write("\n".join(table) + "\n\n")
    sys.stdout.write("追加记录 %d 条（已记录 %d / 被拒 %d / 未处理 %d）\n" % (appended, accepted, rejected, skipped))
    return EXIT_BLOCKED if rejected else EXIT_OK


def cmd_judge(args):
    workdir = resolve_workdir(args.workdir)
    if workdir is None:
        print_input_error([{"code": "E-ARGS", "msg": "--workdir 不存在或不是目录：%s" % args.workdir}])
        return EXIT_INPUT
    state_dir = resolve_state_dir(args.state_dir, workdir)
    contract, records, state, problems, input_error = load_frozen(workdir, state_dir)
    if input_error:
        print_input_error([input_error])
        return EXIT_INPUT
    if problems:
        text = render_receipt(contract, [], "ledger", integrity_issues=problems)
        write_text_file(state_dir / "receipt.md", text)
        sys.stdout.write(text)
        return EXIT_BLOCKED
    rows = adjudicate(contract, records, workdir, has_freeze=True)
    text = render_receipt(contract, rows, "ledger")
    write_text_file(state_dir / "receipt.md", text)
    sys.stdout.write(text)
    return EXIT_OK if all_verified(rows) else EXIT_BLOCKED


def cmd_revise(args):
    workdir = resolve_workdir(args.workdir)
    if workdir is None:
        print_input_error([{"code": "E-ARGS", "msg": "--workdir 不存在或不是目录：%s" % args.workdir}])
        return EXIT_INPUT
    state_dir = resolve_state_dir(args.state_dir, workdir)
    contract, records, state, problems, input_error = load_frozen(workdir, state_dir)
    if input_error:
        print_input_error([input_error])
        return EXIT_INPUT
    if problems:
        print_integrity_block(problems, "未做任何修订；先修复或从备份恢复台账。")
        return EXIT_BLOCKED
    doc, read_error = load_contract(args.contract)
    if read_error:
        print_input_error([read_error])
        return EXIT_INPUT
    errors, warnings = validate_contract(doc, "ledger", workdir)
    for key in ("version", "digest"):
        if key in doc:
            warn(warnings, "W-UNKNOWN-FIELD", "新契约里的 %s 由脚本管理，已忽略" % key)
    emit_warnings(warnings)
    if errors:
        print_input_error(errors, "契约校验失败：%d 项" % len(errors))
        return EXIT_INPUT
    new_items = []
    for raw_item in doc["items"]:
        item = canonical_item(raw_item)
        item["digest"] = item_digest(item)
        new_items.append(item)
    old_version = int(contract.get("version", 1))
    archive = state_dir / ("contract.v%d.json" % old_version)
    if archive.exists():
        print_input_error([{"code": "E-STATE-CORRUPT",
                            "msg": "归档文件已存在，不覆盖：%s" % rel_display(archive, workdir)}])
        return EXIT_INPUT
    old_map = {item["id"]: item.get("digest") for item in contract.get("items") or []}
    new_map = {item["id"]: item["digest"] for item in new_items}
    added = sorted([i for i in new_map if i not in old_map])
    removed = sorted([i for i in old_map if i not in new_map])
    changed = sorted([i for i in new_map if i in old_map and new_map[i] != old_map[i]])
    new_version = old_version + 1
    source = doc["source"]
    frozen = {
        "schema": CONTRACT_SCHEMA,
        "version": new_version,
        "frozen_at": utc_now(),
        "source": {"kind": source.get("kind"), "ref": source.get("ref", "") or "", "text": source["text"]},
        "items": new_items,
    }
    try:
        shutil.copyfile(str(state_dir / "contract.json"), str(archive))
        write_text_file(state_dir / "contract.json", dump_json(frozen))
    except OSError as exc:
        print_input_error([{"code": "E-STATE-CORRUPT", "msg": "写入状态目录失败：%s" % exc}])
        return EXIT_INPUT
    seq_next = int(state.get("ledger_seq") or len(records)) + 1
    prev_hash = state.get("ledger_head") or GENESIS_HASH
    payload = {"kind": "revise", "item": None, "items_added": added,
               "items_removed": removed, "items_changed": changed}
    rec = {"seq": seq_next, "kind": "revise", "at": utc_now(), "contract_version": new_version,
           "item": None, "digest": None, "items_added": added, "items_removed": removed,
           "items_changed": changed, "prev_hash": prev_hash}
    rec["hash"] = record_hash(rec)
    append_text_file(state_dir / "ledger.jsonl", ledger_line(rec))
    write_text_file(state_dir / "state.json", dump_json(state_object(new_version, seq_next, rec["hash"])))
    def seg(label, ids):
        text = "%s %d" % (label, len(ids))
        if ids:
            text += "（%s）" % ", ".join(ids)
        return text
    sys.stdout.write("已修订：契约 v%d \u2192 v%d；%s / %s / %s\n"
                     % (old_version, new_version, seg("新增", added), seg("删除", removed), seg("变更", changed)))
    sys.stdout.write(render_item_table(frozen) + "\n")
    return EXIT_OK


# --------------------------------------------------------------- selftest

def _mini_contract(items, text="甲 乙 丙 丁"):
    return {"schema": CONTRACT_SCHEMA, "source": {"kind": "user-message", "ref": "", "text": text},
            "items": items}


def selftest():
    checks = []

    def check(group, condition, message):
        checks.append((group, bool(condition), message))

    # ---- G1 规范化与定位
    text = "line one\nline two\r\nline three"
    loc = locate("line two line three", text)
    check("G1", loc is not None and loc["line"] == 2, "空白折叠后仍能定位且行号正确")
    check("G1", locate("LINE TWO", text) is None, "大小写敏感：大小写不同不得定位")
    check("G1", locate("120", "值：１２０ 元") is not None, "NFKC：全角数字可被半角引文定位")
    check("G1", locate("abcd", "a\u200bb\ufeffcd") is not None, "零宽字符与 BOM 被忽略")

    # ---- G2 哈希与链
    check("G2", canonical_bytes({"b": 1, "a": [2, 3]}) == b'{"a":[2,3],"b":1}',
          "canonical 稳定：键序与分隔符固定")
    base = {"seq": 1, "kind": "genesis", "at": "2026-01-01T00:00:00Z", "contract_version": 1,
            "item": None, "prev_hash": GENESIS_HASH}
    h1 = record_hash(base)
    mutated = dict(base)
    mutated["at"] = "2026-01-02T00:00:00Z"
    check("G2", record_hash(mutated) != h1, "记录改任一字段则 hash 改变")
    rec1 = dict(base)
    rec1["hash"] = h1
    rec2 = {"seq": 2, "kind": "proof", "at": "2026-01-01T00:00:01Z", "contract_version": 1,
            "item": "K1", "prev_hash": h1}
    rec2["hash"] = record_hash(rec2)
    state = {"schema": STATE_SCHEMA, "contract_version": 1, "ledger_seq": 2, "ledger_head": rec2["hash"]}
    check("G2", verify_chain([rec1, rec2], [], state, {"version": 1}) == [],
          "prev_hash 链手工核对一致")
    check("G2", GENESIS_HASH == "0" * 64, "创世 prev_hash 为 64 个 0")

    # ---- G3 回执渲染
    ctr = _mini_contract([
        {"id": "K1", "statement": "甲", "quote": "甲", "class": "machine"},
        {"id": "K2", "statement": "乙", "quote": "乙", "class": "machine"},
    ])
    ok_row = {"id": "K1", "statement": "甲", "class": "machine", "status": "verified",
              "category": None, "detail": "", "summary": 'exit 0；stdout 命中 "OK"'}
    ok_row2 = {"id": "K2", "statement": "乙", "class": "machine", "status": "verified",
               "category": None, "detail": "", "summary": 'exit 0；stdout 命中 "OK"'}
    bad_row = {"id": "K2", "statement": "乙", "class": "machine", "status": "rejected",
               "category": "exit-code-mismatch", "detail": "exit 2，期望 0", "summary": "exit 2（期望 0）"}
    pass_text = render_receipt(ctr, [ok_row, ok_row2], "receipt")
    check("G3", "结论：通过（2/2 条达成）" in pass_text, "PASS 回执含结论行")
    check("G3", "未留档、未防篡改" in pass_text, "PASS 回执含轻量页脚声明")
    check("G3", all(tag in pass_text for tag in ("计数：条目 2", "机器验证 2", "判读验证 0", "用户确认 0",
                                                 "未验证 0", "失效 0", "被拒 0", "待确认 0", "外部阻塞 0")),
          "计数 9 项齐全")
    check("G3", render_receipt(ctr, [ok_row, ok_row2], "receipt") == pass_text, "两次渲染字节相同")
    block_text = render_receipt(ctr, [ok_row, bad_row], "receipt")
    check("G3", ("未通过" in block_text) and ("剩余 1 项" in block_text) and ("不得宣称完成" in block_text),
          "BLOCKED 首段含未通过/剩余项数/不得宣称完成")
    check("G3", not any(word in block_text for word in BANNED), "BLOCKED 全文不含三个禁语")

    # ---- G4 禁语折叠
    ctr4 = _mini_contract([
        {"id": "K1", "statement": "导出功能已完成", "quote": "甲", "class": "machine"},
        {"id": "K2", "statement": "乙", "quote": "乙", "class": "machine"},
    ])
    row4a = dict(ok_row, statement="导出功能已完成")
    folded = render_receipt(ctr4, [row4a, bad_row], "receipt")
    check("G4", ("已\u00b7完成" in folded) and ("已完成" not in folded.replace("已\u00b7完成", "")),
          "BLOCKED 把陈述里的禁语折叠为已·完成")
    plain = render_receipt(ctr4, [row4a, ok_row2], "receipt")
    check("G4", ("已完成" in plain) and ("已\u00b7完成" not in plain), "PASS 回执不做折叠")

    # ---- G5 决策表 8 行
    tmp_root = Path(tempfile.mkdtemp(prefix="yanzhen-st-"))
    try:
        artifact = tmp_root / "a.md"
        write_text_file(artifact, "alpha beta\n")
        item_x = {"id": "X", "statement": "s", "quote": "s", "class": "machine", "digest": "deadbeefdeadbeef"}
        row = adjudicate_item(item_x, None, tmp_root, True)
        check("G5", row["status"] == "stale" and row["category"] == "item-revised",
              "决策表 1：我方摘要与条目不符=条目已修订")
        item_y = {"id": "Y", "statement": "s", "quote": "s", "class": "user", "judgement": "口径"}
        check("G5", adjudicate_item(item_y, None, tmp_root, False)["status"] == "awaiting-user",
              "决策表 2：user 无记录=待确认")
        item_z = {"id": "Z", "statement": "s", "quote": "s", "class": "machine"}
        check("G5", adjudicate_item(item_z, None, tmp_root, False)["status"] == "unverified",
              "决策表 2：machine 无记录=未验证")
        stale_rec = {"kind": "proof", "item": "Z", "digest": "oldoldoldoldoldold", "status": "accepted"}
        check("G5", adjudicate_item(item_z, stale_rec, tmp_root, False)["category"] == "item-revised",
              "决策表 3：记录摘要不符=条目已修订")
        block_rec = {"kind": "block", "item": "Z", "digest": item_digest(item_z), "status": "blocked",
                     "evidence": {"reason": "外部状态读不到"}}
        check("G5", adjudicate_item(item_z, block_rec, tmp_root, False)["status"] == "blocked-external",
              "决策表 4：block 记录=外部阻塞")
        reject_rec = {"kind": "proof", "item": "Z", "digest": item_digest(item_z), "status": "rejected",
                      "category": "exit-code-mismatch", "detail": "exit 2，期望 0",
                      "observation": {"exit_code": 2, "expect_exit_code": 0}}
        check("G5", adjudicate_item(item_z, reject_rec, tmp_root, False)["status"] == "rejected",
              "决策表 5：rejected 记录=被拒")
        item_art = {"id": "A", "statement": "s", "quote": "s", "class": "machine",
                    "expect": {"exit_code": 0, "stdout_has": ["x"], "artifacts": ["a.md"]}}
        old_sha = sha256_hex(artifact.read_bytes())
        obs_rec = {"kind": "proof", "item": "A", "digest": item_digest(item_art), "status": "accepted",
                   "observation": {"exit_code": 0, "artifacts": [
                       {"path": "a.md", "exists": True, "bytes": 11, "sha256": old_sha}]}}
        write_text_file(artifact, "alpha beta gamma\n")
        row = adjudicate_item(item_art, obs_rec, tmp_root, False)
        check("G5", row["status"] == "stale" and row["category"] == "artifact-changed",
              "决策表 6：产物哈希变化=产物已变更")
        item_plain = {"id": "P", "statement": "s", "quote": "s", "class": "machine",
                      "expect": {"exit_code": 0, "stdout_has": ["x"]}}
        plain_rec = {"kind": "proof", "item": "P", "digest": item_digest(item_plain), "status": "accepted",
                     "observation": {"exit_code": 0, "artifacts": []}}
        check("G5", adjudicate_item(item_plain, plain_rec, tmp_root, False)["status"] == "verified",
              "决策表 6 反例：无产物声明的条目不会 stale")
        now_sha = sha256_hex(artifact.read_bytes())
        item_att = {"id": "T", "statement": "s", "quote": "s", "class": "attested", "artifact": "a.md",
                    "evidence_quote": "引文不在文件里", "judgement": "判读"}
        att_rec = {"kind": "proof", "item": "T", "digest": item_digest(item_att), "status": "accepted",
                   "evidence": {"artifact": "a.md", "sha256": now_sha, "bytes": 17,
                                "evidence_quote": "引文不在文件里", "judgement": "判读", "line": 1}}
        check("G5", adjudicate_item(item_att, att_rec, tmp_root, False)["category"] == "quote-not-found",
              "决策表 7：产物未变但引文定位失败=引文无法定位")
    finally:
        shutil.rmtree(str(tmp_root), ignore_errors=True)

    # ---- G6 校验码
    good_item = {"id": "K1", "statement": "陈述一", "quote": "引文一", "class": "machine",
                 "command": ["${PYTHON}", "-c", "print('OK')"], "expect": {"stdout_has": ["OK"]}}
    src = "引文一 引文二 引文三"

    def doc_of(items):
        return {"schema": CONTRACT_SCHEMA, "source": {"kind": "user-message", "text": src}, "items": items}

    cases = []
    bad_quote = dict(good_item)
    bad_quote["quote"] = "引文四"
    cases.append(("E-QUOTE-NOT-IN-SOURCE", doc_of([bad_quote]), "receipt"))
    att = {"id": "A1", "statement": "陈述", "quote": "引文一", "class": "attested", "artifact": "a.md",
           "evidence_quote": "x", "judgement": "判读"}
    cases.append(("E-NO-MACHINE", doc_of([att, dict(att, id="A2"), dict(att, id="A3")]), "receipt"))
    no_obs = dict(good_item)
    no_obs["expect"] = {"exit_code": 0}
    cases.append(("E-MACHINE-NO-OBSERVATION", doc_of([no_obs]), "receipt"))
    cases.append(("E-ID-DUP", doc_of([good_item, dict(good_item)]), "receipt"))
    cases.append(("E-ID-FORM", doc_of([dict(good_item, id="bad id")]), "receipt"))
    cases.append(("E-CLASS", doc_of([dict(good_item, id="K9", **{"class": "auto"})]), "receipt"))
    no_command = dict(good_item)
    no_command.pop("command")
    cases.append(("E-MACHINE-NO-COMMAND", doc_of([no_command]), "receipt"))
    cases.append(("E-CMD-PLACEHOLDER",
                  doc_of([dict(good_item, command=["${BASH}", "-c", "x"])]), "receipt"))
    cases.append(("E-TIMEOUT-RANGE", doc_of([dict(good_item, timeout=999)]), "receipt"))
    cases.append(("E-PATH-ABSOLUTE",
                  doc_of([dict(good_item, expect={"stdout_has": ["OK"], "artifacts": ["/etc/passwd"]})]), "receipt"))
    cases.append(("E-PATH-ESCAPE",
                  doc_of([dict(good_item, expect={"stdout_has": ["OK"], "artifacts": ["../x.md"]})]), "receipt"))
    cases.append(("E-PATTERN-REGEX",
                  doc_of([dict(good_item, expect={"stdout_has": ["re:("]})]), "receipt"))
    missing_att = {"id": "A1", "statement": "陈述", "quote": "引文一", "class": "attested", "artifact": "a.md"}
    cases.append(("E-ATTESTED-FIELDS", doc_of([good_item, missing_att]), "receipt"))
    user_item = {"id": "U1", "statement": "陈述", "quote": "引文一", "class": "user", "judgement": "判读",
                 "user_confirm": "好"}
    cases.append(("E-USER-FIELDS", doc_of([good_item, user_item]), "ledger"))
    cases.append(("E-NO-ITEMS", doc_of([]), "receipt"))
    bad_schema = doc_of([good_item])
    bad_schema["schema"] = "yanzhen.contract/9"
    cases.append(("E-CONTRACT-SCHEMA", bad_schema, "receipt"))
    bad_source = doc_of([good_item])
    bad_source["source"] = {"kind": "user-message", "text": "   "}
    cases.append(("E-SOURCE-TEXT", bad_source, "receipt"))
    long_statement = dict(good_item, statement="长" * 301)
    cases.append(("E-ITEM-FIELDS", doc_of([long_statement]), "receipt"))
    probe_dir = Path(tempfile.mkdtemp(prefix="yanzhen-st-"))
    try:
        for code, doc, mode in cases:
            found_errors, _ = validate_contract(doc, mode, probe_dir)
            codes = [e["code"] for e in found_errors]
            check("G6", code in codes, "校验码 %s 可被最小坏契约触发" % code)
    finally:
        shutil.rmtree(str(probe_dir), ignore_errors=True)

    # ---- G7 退出码映射
    exit_dir = Path(tempfile.mkdtemp(prefix="yanzhen-st-"))
    try:
        inbox = exit_dir / "in"
        inbox.mkdir(parents=True, exist_ok=True)
        pass_doc = {"schema": CONTRACT_SCHEMA, "source": {"kind": "user-message", "text": "引文一 引文二"},
                    "items": [{"id": "K1", "statement": "打印 OK", "quote": "引文一", "class": "machine",
                               "command": ["${PYTHON}", "-c", "print('OK')"], "expect": {"stdout_has": ["OK"]}}]}
        block_doc = {"schema": CONTRACT_SCHEMA, "source": {"kind": "user-message", "text": "引文一 引文二"},
                     "items": [{"id": "K1", "statement": "打印 OK", "quote": "引文一", "class": "machine",
                                "command": ["${PYTHON}", "-c", "import sys;print('OK');sys.exit(2)"],
                                "expect": {"stdout_has": ["OK"]}}]}
        write_text_file(inbox / "pass.json", dump_json(pass_doc))
        write_text_file(inbox / "block.json", dump_json(block_doc))
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            rc_pass = main(["receipt", "--workdir", str(exit_dir), "--contract", str(inbox / "pass.json")])
        check("G7", rc_pass == 0 and "结论：通过" in buffer.getvalue(), "PASS 回执返回 0")
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            rc_block = main(["receipt", "--workdir", str(exit_dir), "--contract", str(inbox / "block.json")])
        check("G7", rc_block == 1 and "未通过" in buffer.getvalue(), "BLOCKED 回执返回 1")
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            rc_input = main(["receipt", "--workdir", str(exit_dir),
                             "--contract", str(inbox / "no-such-file.json")])
        err_text = buffer.getvalue()
        check("G7", rc_input == 2 and "INPUT-ERROR" in err_text, "输入错误返回 2")
        check("G7", "\u901a\u8fc7" not in err_text, "exit 2 输出不含「通过」二字")
    finally:
        shutil.rmtree(str(exit_dir), ignore_errors=True)

    # ---- G8 摘要与截断
    check("G8", len(clip_summary("x" * 200)) == SUMMARY_CLIP, "摘要截断为 120 字符")
    check("G8", clip_summary("short") == "short", "短摘要不被改动")
    clipped_frag = frag("y" * 50, CELL_CLIP)
    check("G8", len(clipped_frag) == CELL_CLIP + 1 and clipped_frag.endswith("\u2026"),
          "片段截断为 30 字符 + 省略号")
    check("G8", cell_text("a|b", 30) == "a\\|b", "表格单元格里的竖线被转义")
    check("G8", cell_text("a\nb\rc", 30) == "a b c", "换行折叠为单个空格")
    check("G8", len(clip_raw("z" * 200, MODE_CLIP)) == MODE_CLIP, "条目表方式列截断为 80 字符")

    # ---- G9 文本抽取
    extract_dir = Path(tempfile.mkdtemp(prefix="yanzhen-st-"))
    try:
        docx = extract_dir / "doc.docx"
        with zipfile.ZipFile(str(docx), "w") as zf:
            zf.writestr("word/document.xml",
                        '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="urn:w"><w:body>'
                        '<w:p><w:r><w:t>章节正文内容</w:t></w:r></w:p></w:body></w:document>')
        extracted, problem = read_text_of(docx, "doc.docx")
        check("G9", problem is None and "章节正文内容" in (extracted or ""), "zip/xml 容器可抽取文本")
        junk = extract_dir / "junk.bin"
        junk.write_bytes(b"\x80\x81\x82\x00\x01\x02")
        _, problem = read_text_of(junk, "junk.bin")
        check("G9", problem is not None and "无法按文本解析" in problem, "二进制垃圾被显式拒绝")
        _, problem = read_text_of(extract_dir / "missing.md", "missing.md")
        check("G9", problem is not None and "产物不存在" in problem, "缺失产物的错误可读")
        pdf = extract_dir / "paper.pdf"
        pdf.write_bytes(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        _, problem = read_text_of(pdf, "paper.pdf")
        check("G9", problem is not None and "无法按文本解析" in problem, "PDF 显式拒绝而不是读出乱码")
    finally:
        shutil.rmtree(str(extract_dir), ignore_errors=True)

    # ---- G10 标签映射
    check("G10", len(STATUS_LABELS) == 6 and len(set(STATUS_LABELS.values())) == 6,
          "6 种状态标签齐全且不重复")
    check("G10", len(CLASS_LABELS) == 3 and len(set(CLASS_LABELS.values())) == 3,
          "3 种类别标签齐全且不重复")
    check("G10", len(CATEGORIES) == 11 and len({v["label"] for v in CATEGORIES.values()}) == 11,
          "11 类缺口中文名齐全且不重复")
    check("G10", all(v["fix"] and v["bucket"] in BUCKET_ORDER for v in CATEGORIES.values()),
          "11 类缺口都有补证方向与合法缺口桶")

    # ---- G11 状态结构损坏（P1-01）与 CRLF 匹配视图（P1-02）
    g11_root = Path(tempfile.mkdtemp(prefix="yanzhen-st-"))
    try:
        ws = g11_root / "w"
        ws.mkdir()
        g11_doc = {"schema": CONTRACT_SCHEMA, "source": {"kind": "user-message", "text": "引文一 引文二"},
                   "items": [{"id": "K1", "statement": "打印 CHARS", "quote": "引文一", "class": "machine",
                              "command": ["${PYTHON}", "-c", "print('CHARS=12')"],
                              "expect": {"exit_code": 0, "stdout_has": ["re:CHARS=\\d+$"]}},
                             {"id": "K2", "statement": "打印 OK", "quote": "引文二", "class": "machine",
                              "command": ["${PYTHON}", "-c", "print('OK')"],
                              "expect": {"exit_code": 0, "stdout_has": ["OK"]}}]}
        g11_in = g11_root / "contract-in.json"
        write_text_file(g11_in, dump_json(g11_doc))
        sdir = ws / ".yanzhen"

        def g11_run(argv):
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    rc = main(argv + ["--workdir", str(ws)])
            except Exception as exc:  # a crash is exactly what G11 guards against
                return None, "%s: %s" % (type(exc).__name__, exc)
            return rc, buf.getvalue()

        rc, _ = g11_run(["freeze", "--contract", str(g11_in)])
        check("G11", rc == 0, "G11 前置：契约可冻结")
        good = {name: (sdir / name).read_bytes() for name in ("contract.json", "ledger.jsonl", "state.json")}

        def g11_restore():
            for name, data in good.items():
                (sdir / name).write_bytes(data)

        def g11_bad(target, payload, argv):
            g11_restore()
            (sdir / target).write_bytes(payload)
            return g11_run(argv)

        shapes = [("state.json", "为数组", b"[]"), ("state.json", "为空对象", b"{}"),
                  ("state.json", "为 null", b"null"), ("state.json", "为字符串", b'"x"'),
                  ("state.json", "为数字", b"123"), ("contract.json", "为数组", b"[]"),
                  ("contract.json", "为 null", b"null"), ("contract.json", "为空对象", b"{}"),
                  ("contract.json", "的 items 为 [1]", b'{"items":[1]}'),
                  ("contract.json", "的条目缺 id", b'{"items":[{"class":"machine"}]}')]
        for target, label, payload in shapes:
            rc, text = g11_bad(target, payload, ["judge"])
            check("G11", rc == 2 and "INPUT-ERROR" in text and "E-STATE-CORRUPT" in text
                  and "\u901a\u8fc7" not in text, "judge：%s %s → exit 2 + E-STATE-CORRUPT" % (target, label))
        rc, text = g11_bad("state.json", b'{"schema":"yanzhen.state/1"}', ["prove"])
        check("G11", rc == 2 and "E-STATE-CORRUPT" in text and "\u901a\u8fc7" not in text,
              "prove：state.json 缺尾锚字段 → exit 2")
        rc, text = g11_bad("contract.json", b'{"items":[]}', ["revise", "--contract", str(g11_in)])
        check("G11", rc == 2 and "E-STATE-CORRUPT" in text, "revise：contract.json items 为空 → exit 2")

        # 类型合法但值不对 → 仍走完整性校验 exit 1
        g11_restore()
        (sdir / "ledger.jsonl").write_bytes(good["ledger.jsonl"] + b"[]\n")
        rc, text = g11_run(["judge"])
        check("G11", rc == 1 and "台账完整性校验失败" in text and "第 2 行" in text,
              "ledger.jsonl 混入 [] → 仍是完整性问题 exit 1 并点名行号")
        g11_restore()
        state_doc = json.loads(good["state.json"].decode("utf-8"))
        state_doc["ledger_seq"] = 99
        write_text_file(sdir / "state.json", dump_json(state_doc))
        rc, text = g11_run(["judge"])
        check("G11", rc == 1 and "台账完整性校验失败" in text,
              "state.json 类型合法但 ledger_seq 不对 → 完整性失败 exit 1")

        # 匹配视图：CRLF 归一、去尾换行；存储仍取原始字节
        check("G11", match_view("a\r\nb\r\n") == "a\nb" and match_view("a\rb") == "a\nb",
              "匹配视图：CRLF 与孤立 CR 归一为 LF 并去掉末尾换行")
        check("G11", pattern_hit("re:CHARS=\\d+$", "CHARS=12\r\n") and pattern_hit("re:CHARS=\\d+\\Z", "CHARS=12\r\n"),
              "CRLF 下 $ 与 \\Z 锚点都能命中")
        check("G11", not pattern_hit("re:CHARS=\\d+XX", "CHARS=12\r\n"), "匹配视图不放松真正的失配")
        g11_restore()
        rc, text = g11_run(["prove"])
        check("G11", rc == 0 and "已记录 2" in text, "prove：CRLF 下带 $ 锚点的条目被接受")
        rows = [json.loads(x) for x in (sdir / "ledger.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        first = [r for r in rows if r.get("item") == "K1"][-1]
        obs = first.get("observation") or {}
        check("G11", first.get("status") == "accepted" and obs.get("stdout_bytes") == 10
              and obs.get("stdout_sha256") == sha256_hex(b"CHARS=12\r\n")
              and "\r\n" in obs.get("stdout_head", ""),
              "存储仍取原始字节：stdout_head 保留 CRLF，字节数与 sha256 未改写")
    finally:
        shutil.rmtree(str(g11_root), ignore_errors=True)

    groups = sorted({c[0] for c in checks})
    failed = [c for c in checks if not c[1]]
    if failed:
        sys.stdout.write("selftest: %d groups, %d assertions, %d failed\n" % (len(groups), len(checks), len(failed)))
        for group, _, message in failed:
            sys.stdout.write("  [FAIL] %s: %s\n" % (group, message))
        return EXIT_BLOCKED
    sys.stdout.write("selftest: %d groups, %d assertions, ok\n" % (len(groups), len(checks)))
    return EXIT_OK


# ----------------------------------------------------------------- fixtures

def snapshot(root, exclude_dir=None):
    out = {}
    root = Path(root)
    exclude = None
    if exclude_dir is not None:
        try:
            exclude = Path(exclude_dir).resolve()
        except OSError:
            exclude = None
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if exclude is not None:
            try:
                resolved.relative_to(exclude)
                continue
            except ValueError:
                pass
        rel = path.relative_to(root).as_posix()
        if "__pycache__" in rel.split("/"):
            continue
        try:
            out[rel] = sha256_hex(path.read_bytes())
        except OSError:
            out[rel] = "?"
    return out


def snapshot_diff(before, after):
    changes = []
    for key in sorted(set(before) | set(after)):
        if key not in before:
            changes.append("+%s" % key)
        elif key not in after:
            changes.append("-%s" % key)
        elif before[key] != after[key]:
            changes.append("~%s" % key)
    return changes


def subst(text, mapping):
    out = str(text)
    for key, value in mapping.items():
        out = out.replace(key, value)
    return out


def run_step(step, number, mapping, workdir, root, stdouts):
    op = step.get("op")
    if op == "run":
        args = [subst(a, mapping) for a in (step.get("args") or [])]
        cwd = subst(step.get("cwd"), mapping) if step.get("cwd") else str(workdir)
        buffer_out = io.StringIO()
        buffer_err = io.StringIO()
        previous_cwd = os.getcwd()
        started = time.time()
        try:
            os.chdir(cwd)
            with contextlib.redirect_stdout(buffer_out), contextlib.redirect_stderr(buffer_err):
                try:
                    rc = main(args)
                except SystemExit as exc:
                    rc = exc.code if isinstance(exc.code, int) else 1
        finally:
            os.chdir(previous_cwd)
        elapsed = time.time() - started
        out_text = buffer_out.getvalue()
        err_text = buffer_err.getvalue()
        limit = step.get("max_seconds")
        if limit is not None and elapsed > float(limit):
            return False, "耗时 %.1fs 超过 max_seconds %s" % (elapsed, limit)
        if step.get("expect_exit") is not None and rc != int(step["expect_exit"]):
            head = out_text.split("\n")[0][:80]
            return False, "退出码 %s，期望 %s（stdout 首行：%s）" % (rc, step["expect_exit"], head)
        for pattern in (step.get("stdout_has") or []):
            if pattern not in out_text:
                return False, "stdout 缺少 %s" % q(pattern)
        for pattern in (step.get("stdout_lacks") or []):
            if pattern in out_text:
                return False, "stdout 不应出现 %s" % q(pattern)
        for pattern in (step.get("stderr_has") or []):
            if pattern not in err_text:
                return False, "stderr 缺少 %s" % q(pattern)
        if step.get("count_stdout"):
            stdouts[number] = out_text
        if step.get("same_stdout_as") is not None:
            reference = stdouts.get(int(step["same_stdout_as"]))
            if reference is None:
                return False, "same_stdout_as 指向的步骤没有 count_stdout"
            if reference != out_text:
                return False, "stdout 与第 %s 步不是逐字节一致" % step["same_stdout_as"]
        for raw in (step.get("expect_exists") or []):
            path = Path(subst(raw, mapping))
            if not path.exists():
                return False, "期望存在的文件不存在：%s" % path
        for raw in (step.get("expect_missing") or []):
            path = Path(subst(raw, mapping))
            if path.exists():
                return False, "期望不存在的文件存在：%s" % path
        return True, ""
    if op in ("write", "append", "patch", "drop_line"):
        path = Path(subst(step.get("path", ""), mapping))
        try:
            path.resolve().relative_to(root.resolve())
        except (ValueError, OSError):
            return False, "写入路径越出夹具目录：%s" % path
        if op == "write":
            path.parent.mkdir(parents=True, exist_ok=True)
            write_text_file(path, subst(step.get("content", ""), mapping))
            return True, ""
        if not path.exists():
            return False, "目标文件不存在：%s" % path
        text = path.read_bytes().decode("utf-8")
        if op == "append":
            append_text_file(path, subst(step.get("content", ""), mapping) + "\n")
            return True, ""
        if op == "patch":
            find = subst(step.get("find", ""), mapping)
            replace = subst(step.get("replace", ""), mapping)
            count = int(step.get("count", 1))
            if find not in text:
                return False, "patch 未命中：%s" % find
            write_text_file(path, text.replace(find, replace, count))
            return True, ""
        line_no = int(step.get("line", 0))
        lines = text.split("\n")
        if line_no < 1 or line_no > len(lines):
            return False, "drop_line 行号越界：%s" % line_no
        del lines[line_no - 1]
        write_text_file(path, "\n".join(lines))
        return True, ""
    if op == "snap":
        return True, ""
    return False, "未知 op：%s" % op


def run_one_fixture(doc):
    root = Path(tempfile.mkdtemp(prefix="yanzhen-"))
    try:
        workdir = root / "work"
        workdir.mkdir(parents=True, exist_ok=True)
        inbox = root / "in"
        inbox.mkdir(parents=True, exist_ok=True)
        for rel, content in (doc.get("files") or {}).items():
            path = workdir / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, str):
                write_text_file(path, content)
            else:
                write_text_file(path, dump_json(content))
        mapping = {
            "{workdir}": str(workdir),
            "{state}": str(workdir / ".yanzhen"),
            "{contract}": str(inbox / "contract.json"),
            "{contract2}": str(inbox / "contract2.json"),
            "{evidence}": str(inbox / "evidence.json"),
            "{tmp}": str(root),
        }
        if doc.get("contract") is not None:
            write_text_file(inbox / "contract.json", dump_json(doc["contract"]))
        if doc.get("contract2") is not None:
            write_text_file(inbox / "contract2.json", dump_json(doc["contract2"]))
        evidence = doc.get("evidence") or {"schema": EVIDENCE_SCHEMA}
        write_text_file(inbox / "evidence.json", dump_json(evidence))
        before = snapshot(workdir, workdir / ".yanzhen") if doc.get("snapshots") else None
        stdouts = {}
        for number, step in enumerate(doc.get("steps") or [], 1):
            ok, message = run_step(step, number, mapping, workdir, root, stdouts)
            if not ok:
                return False, "step %d: %s" % (number, message)
        if doc.get("snapshots"):
            after = snapshot(workdir, workdir / ".yanzhen")
            if before != after:
                return False, "工作区快照有变化：%s" % "、".join(snapshot_diff(before, after))
        return True, ""
    finally:
        shutil.rmtree(str(root), ignore_errors=True)


def run_fixtures(name=None):
    if not FIXTURE_DIR.is_dir():
        sys.stdout.write("fixtures: 0/0 ok (fixtures 目录不存在)\n")
        return EXIT_BLOCKED
    paths = sorted(FIXTURE_DIR.glob("*.json"))
    if not paths:
        sys.stdout.write("fixtures: 0/0 ok (没有夹具文件)\n")
        return EXIT_BLOCKED
    total = 0
    ok_count = 0
    failures = []
    for path in paths:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            if name and name not in path.stem:
                continue
            total += 1
            failures.append((path.stem, "夹具文件不是合法 JSON（%s）" % exc))
            continue
        fixture_name = doc.get("name") or path.stem
        if name and (name not in path.stem) and (name not in fixture_name):
            continue
        total += 1
        ok, message = run_one_fixture(doc)
        if ok:
            ok_count += 1
            sys.stdout.write("[ok] %s  domain=%s expect=%s steps=%d\n"
                             % (fixture_name, doc.get("domain", "-"), doc.get("expect", "-"),
                                len(doc.get("steps") or [])))
        else:
            failures.append((fixture_name, message))
    if failures:
        sys.stdout.write("fixtures: %d/%d ok, %d failed\n" % (ok_count, total, len(failures)))
        for fixture_name, message in failures:
            sys.stdout.write("[FAIL] %s  %s\n" % (fixture_name, message))
        return EXIT_BLOCKED
    sys.stdout.write("fixtures: %d/%d ok\n" % (ok_count, total))
    return EXIT_OK


# --------------------------------------------------------------- cli parsing

class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ArgsError(message)


def build_parser():
    parser = Parser(prog="yanzhen", add_help=True,
                    description="yanzhen %s - pre-delivery verification gate" % TOOL_VERSION)
    parser.add_argument("--version", action="version", version="yanzhen %s" % TOOL_VERSION)
    sub = parser.add_subparsers(dest="command", parser_class=Parser)
    sub.required = True

    receipt = sub.add_parser("receipt", add_help=True, allow_abbrev=False,
                             help="receipt mode: validate, run, adjudicate, print a receipt (no files written)")
    receipt.add_argument("--workdir", default=None)
    receipt.add_argument("--contract", required=True)
    receipt.add_argument("--show-items", action="store_true", dest="show_items")

    freeze = sub.add_parser("freeze", add_help=True, allow_abbrev=False,
                            help="ledger mode: validate and freeze a contract into the state directory")
    freeze.add_argument("--workdir", default=None)
    freeze.add_argument("--state-dir", default=None, dest="state_dir")
    freeze.add_argument("--contract", required=True)

    prove = sub.add_parser("prove", add_help=True, allow_abbrev=False,
                           help="ledger mode: collect evidence and append records to the ledger")
    prove.add_argument("--workdir", default=None)
    prove.add_argument("--state-dir", default=None, dest="state_dir")
    prove.add_argument("--evidence", default=None)
    prove.add_argument("--only", action="append", default=[])

    judge = sub.add_parser("judge", add_help=True, allow_abbrev=False,
                           help="ledger mode: adjudicate, write receipt.md and print it")
    judge.add_argument("--workdir", default=None)
    judge.add_argument("--state-dir", default=None, dest="state_dir")

    revise = sub.add_parser("revise", add_help=True, allow_abbrev=False,
                            help="ledger mode: archive the old contract and freeze a new version")
    revise.add_argument("--workdir", default=None)
    revise.add_argument("--state-dir", default=None, dest="state_dir")
    revise.add_argument("--contract", required=True)
    return parser


def main(argv=None):
    args_list = list(sys.argv[1:]) if argv is None else list(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", newline="\n")
        except Exception:
            pass
    if args_list:
        head = args_list[0]
        if head in ("--selftest", "selftest"):
            return selftest()
        if head in ("--fixtures", "fixtures"):
            return run_fixtures(args_list[1] if len(args_list) > 1 else None)
    parser = build_parser()
    try:
        args = parser.parse_args(args_list)
    except ArgsError as exc:
        print_input_error([{"code": "E-ARGS", "msg": str(exc)}])
        return EXIT_INPUT
    if args.command == "receipt":
        return cmd_receipt(args)
    if args.command == "freeze":
        return cmd_freeze(args)
    if args.command == "prove":
        return cmd_prove(args)
    if args.command == "judge":
        return cmd_judge(args)
    if args.command == "revise":
        return cmd_revise(args)
    print_input_error([{"code": "E-ARGS", "msg": "未知子命令：%s" % args.command}])
    return EXIT_INPUT


if __name__ == "__main__":
    sys.exit(main())
