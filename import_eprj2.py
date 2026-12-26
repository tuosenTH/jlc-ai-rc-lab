"""Read a local JLCEDA Pro V3 .eprj2 project without opening the vendor editor.

The file is SQLite. V3 stores atom streams, not populated V2 documents, in
history_data. Each history row carries its own 16-byte key, and authenticates
the compressed stream with its history UUID as IV. Never contact an external
service, export the key, execute SQL from a file, or modify its original.
"""
from __future__ import annotations

import base64
import binascii
import io
import json
import re
import sqlite3
import zlib
from contextlib import closing

MIB = 1024 * 1024
MAX_DB = 64 * MIB
MAX_EXPANDED = 96 * MIB         # all expanded revisions combined
MAX_RECORD_BYTES = 16 * MIB
MAX_ATOMS = 420_000
MAX_HISTORY = 4096
MAX_DOCS = 4096
MAX_SQL_STEPS = 25_000_000
HEX = re.compile(r"[0-9A-Fa-f]{32}\Z")
WANTED = frozenset(("SCH_PAGE", "SYMBOL", "DEVICE"))


def _uid(value, description):
    if not isinstance(value, str) or not HEX.fullmatch(value):
        raise ValueError("无效的 EPRJ2 " + description)
    return value


def _table(c, name, required=True):
    # A view / virtual-table must never be invoked by a crafted upload.
    row = c.execute("SELECT type,sql FROM sqlite_schema WHERE name=?", (name,)).fetchone()
    if not row and not required:
        return False
    if not row or row[0] != "table" or not re.match(r"^\s*CREATE\s+TABLE\b", row[1] or "", re.I):
        raise ValueError("EPRJ2 缺少可读取的原生表：" + name)
    return True


def _json(value):
    try:
        return json.loads(value)
    except (ValueError, RecursionError, TypeError) as e:
        raise ValueError("EPRJ2 记录不是有效的 JSON") from e


def _expand(blob, key, iv, remaining):
    try:
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as e:
        raise ValueError("读取 EPRJ2 历史需要在本地 Python 安装 cryptography；不会上传工程。") from e
    if not isinstance(blob, (str, bytes)) or len(blob) > MAX_DB:
        raise ValueError("EPRJ2 历史块过大或无效")
    if remaining <= 0:
        raise ValueError("EPRJ2 解压数据超出限制")
    try:
        encrypted = base64.b64decode(blob, validate=True)
        gz = AESGCM(bytes.fromhex(_uid(key, "历史密钥"))).decrypt(
            bytes.fromhex(_uid(iv, "历史版本号")), encrypted, None)
    except (binascii.Error, InvalidTag, OverflowError) as e:
        raise ValueError("EPRJ2 历史校验失败，文件可能损坏或版本不受支持") from e
    try:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        raw = d.decompress(gz, remaining + 1)
        if len(raw) > remaining or d.unconsumed_tail:
            raise ValueError("EPRJ2 解压数据超出限制")
        if not d.eof or d.unused_data:
            raise ValueError("EPRJ2 历史压缩流不完整或含多余数据")
        return raw
    except zlib.error as e:
        raise ValueError("EPRJ2 历史压缩流损坏") from e


def _history(c, first_branch):
    # Traverse the selected branch and its explicitly referenced ancestors,
    # never choose another branch solely because it has newer timestamps.
    tables, seen_branches, branch, head = [], set(), first_branch, None
    while branch:
        branch = _uid(branch, "分支号")
        if len(seen_branches) >= 128 or branch in seen_branches:
            raise ValueError("EPRJ2 分支链过长或存在环")
        seen_branches.add(branch)
        row = c.execute("SELECT history_uuid,parent_uuid FROM branches WHERE uuid=?", (branch,)).fetchone()
        if not row:
            raise ValueError("EPRJ2 当前分支或其祖先缺失")
        if branch == first_branch:
            head = row[0]
        table = "project_history_" + branch
        if _table(c, table, False):
            tables.append(table)
        branch = row[1]
    if not head:
        raise ValueError("EPRJ2 当前分支没有原理图历史")
    commits, seen = [], set()
    while head:
        _uid(head, "历史版本号")
        if head in seen or len(commits) >= MAX_HISTORY:
            raise ValueError("EPRJ2 历史链过长或成环")
        seen.add(head)
        for table in tables:
            # table is formed exclusively from a validated 32-digit hex id
            row = c.execute(f'SELECT parent,key,num FROM "{table}" WHERE uuid=?', (head,)).fetchone()
            if row:
                break
        else:
            raise ValueError("EPRJ2 分支依赖的历史记录缺失（不以其他分支代替）")
        parent, key, num = row
        if type(num) is not int or not (0 <= num < MAX_HISTORY):
            raise ValueError("EPRJ2 历史分块数量异常")
        commits.append((head, _uid(key, "历史密钥"), num))
        head = parent
    if sum(n + 1 for _, _, n in commits) > MAX_HISTORY:
        raise ValueError("EPRJ2 历史分块过多")
    return reversed(commits)


def _wins(ticket, client, old):
    return old is None or ticket > old[0] or ticket == old[0] and client < old[1]


class _Records:
    def __init__(self, active):
        self.active = active
        self.docs = {}
        self.total = 0
        self.decoder = json.JSONDecoder()

    def add(self, data):
        doc = None
        client = ""
        for line in io.BytesIO(data):
            self.total += 1
            if self.total > MAX_ATOMS or len(line) > MAX_RECORD_BYTES:
                raise ValueError("EPRJ2 原子记录数量或长度超限")
            line = line.strip()
            if not line:
                continue
            try:
                text = line.decode("utf-8")
                head, end = self.decoder.raw_decode(text)
            except (ValueError, RecursionError, UnicodeError) as e:
                raise ValueError("EPRJ2 日志记录头损坏") from e
            if not isinstance(head, dict) or text[end:end+2] != "||":
                raise ValueError("EPRJ2 日志记录缺少分隔符")
            typ = head.get("type")
            if not isinstance(typ, str) or len(typ) > 96:
                raise ValueError("EPRJ2 原子类型无效")
            if typ == "EDIT_HEAD":
                doc = None
                continue
            ticket = head.get("ticket", 0)
            if type(ticket) is not int or ticket < 0:
                raise ValueError("EPRJ2 原子版本号无效")
            if typ == "DOCHEAD":
                raw = text[end + 2:].removesuffix("|")
                meta = _json(raw)
                if not isinstance(meta, dict):
                    raise ValueError("EPRJ2 文档头无效")
                kind, ident = meta.get("docType"), meta.get("uuid")
                if not isinstance(kind, str) or not isinstance(ident, str):
                    raise ValueError("EPRJ2 文档类型或标识无效")
                if kind not in WANTED or kind == "SCH_PAGE" and ident not in self.active:
                    doc = None
                    continue
                if not ident or len(ident) > 160:
                    raise ValueError("EPRJ2 文档标识无效")
                client = meta.get("client", "")
                if not isinstance(client, str) or len(client)>160:
                    raise ValueError("EPRJ2 客户端标识无效")
                doc = self.docs.setdefault((kind, ident), {"header": None, "records": {}})
                if len(self.docs) > MAX_DOCS:
                    raise ValueError("EPRJ2 文档过多")
                if _wins(ticket, client, doc["header"]):
                    doc["header"] = (ticket, client, line)
                continue
            if doc is None:
                continue
            if typ == "DELETE_DOC":
                # The current structure omits deleted pages; a live selected
                # page/library with a whole-document tombstone is ambiguous.
                # Fail closed rather than resurrect old parts/nets.
                raise ValueError("EPRJ2 包含整文档删除历史，暂不能无歧义还原")
            atom = head.get("id")
            if not isinstance(atom, str) or not atom:
                raise ValueError("EPRJ2 原子记录缺少标识")
            rows = doc["records"]
            key = (typ, atom)
            if _wins(ticket, client, rows.get(key)):
                raw = text[end + 2:].removesuffix("|")
                tombstone = not raw or raw.strip() in ('""', 'null')
                rows[key] = (ticket, client, None if tombstone else line)

    def pack(self):
        present = {uid for kind, uid in self.docs if kind == "SCH_PAGE"}
        if present != self.active:
            raise ValueError("EPRJ2 项目列出的原理图页在历史中不完整")
        out = io.BytesIO()
        for doc in self.docs.values():
            out.write(doc["header"][2] + b"\n")
            for _, _, line in doc["records"].values():
                if line is not None:
                    out.write(line + b"\n")
        return out.getvalue()


def _read(c, structure=None):
    for table in ("projects", "branches", "project_structures", "history_data"):
        _table(c, table)
    projects = c.execute("SELECT name,uuid,branch_uuid FROM projects LIMIT 2").fetchall()
    if len(projects) != 1:
        raise ValueError("EPRJ2 应包含一个项目，不能推断当前项目")
    name, project, branch = projects[0]
    branch = _uid(branch, "分支号")
    row = c.execute("SELECT structure FROM project_structures WHERE project_uuid=? AND branch_uuid=? "
                    "ORDER BY ticket DESC,id DESC LIMIT 1", (project, branch)).fetchone()
    if not row or not isinstance(row[0], str) or len(row[0]) > 8 * MIB:
        raise ValueError("EPRJ2 没有可读取的当前项目结构")
    manifest = _json(row[0])
    sheets = manifest.get("sheets") if isinstance(manifest, dict) else None
    if not isinstance(sheets, dict) or not sheets or len(sheets) > 128:
        raise ValueError("EPRJ2 当前项目没有原理图页或页数超限")
    if structure is not None:
        structure.update(manifest)
    records = _Records(set(sheets))
    remaining = MAX_EXPANDED
    for uid, key, num in _history(c, branch):
        for i in range(num + 1):
            chunk_id = uid if not i else f"{uid}-{i}"
            row = c.execute("SELECT dataStr FROM history_data WHERE history_uuid=? AND uuid=?",
                            (uid, chunk_id)).fetchone()
            if not row:
                raise ValueError("EPRJ2 历史数据缺块，不会返回残缺原理图")
            data = _expand(row[0], key, uid, remaining)
            remaining -= len(data)
            records.add(data)
    return str(name or "EPRJ2 工程")[:160], records.pack()


def unpack_eprj2(data: bytes, *, structure=None):
    """Return (project name, consolidated SCH_PAGE + SYMBOL + DEVICE V3 bytes)."""
    if not isinstance(data, bytes) or not data.startswith(b"SQLite format 3\x00"):
        raise ValueError("不是 SQLite 格式的 EPRJ2 项目文件")
    if not (512 <= len(data) <= MAX_DB):
        raise ValueError("EPRJ2 文件长度无效或超过 64 MiB")
    try:
        with closing(sqlite3.connect(":memory:")) as c:
            if not hasattr(c, "deserialize"):
                raise ValueError("本地 EPRJ2 读取器需要支持 sqlite3.deserialize 的 Python 3.11+")
            c.deserialize(data)
            c.execute("PRAGMA trusted_schema=OFF")
            c.execute("PRAGMA query_only=ON")
            c.execute("PRAGMA temp_store=MEMORY")
            c.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_DB)
            c.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 128 * 1024)
            remaining = MAX_SQL_STEPS // 1000
            def progress():
                nonlocal remaining
                remaining -= 1
                return remaining <= 0
            c.set_progress_handler(progress, 1000)
            c.set_authorizer(lambda op, *_: sqlite3.SQLITE_OK
                             if op in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ) else sqlite3.SQLITE_DENY)
            return _read(c, structure)
    except sqlite3.DatabaseError as e:
        raise ValueError("无法读取 EPRJ2 SQLite 项目表或查询已超限") from e


def import_eprj2(data: bytes, *, selection=None) -> dict:
    from import_eprj3 import convert_esch2, make_document
    manifest = {}
    name, atoms = unpack_eprj2(data, structure=manifest)
    doc = make_document(name, convert_esch2(atoms, name=name, default_y_direction='down'))
    if selection is not None:
        schematics = manifest.get('schematics') or {}
        if len(schematics) > 1:
            groups = {}
            for page in doc['pages']:
                owner = manifest['sheets'][page['id'][2:]].get('schematic_uuid')
                if owner not in schematics:
                    raise ValueError('图页缺少可核对的原理图归属，已停止合并')
                groups.setdefault(owner, []).append(page)
            labels = {k: v.get('name') or k for k,v in schematics.items() if k in groups}
            if len(set(labels.values())) != len(labels):
                labels = {k: f'{v} · {k}' for k,v in labels.items()}
            if not selection:
                return dict(schematicGroups=[dict(name=labels[k], pages=[p['name'] for p in pages])
                                             for k,pages in groups.items()])
            owner = next((k for k,v in labels.items() if v==selection), None)
            if not owner:
                raise ValueError('所选原理图组已不存在')
            doc = make_document(selection, groups[owner])
            doc['schematicGroup'] = selection
            doc['importWarnings'].append('仅载入所选版本的原理图，未关联 PCB。')
            return doc
    # The schematic remains authoritative. An optional board supplies separate evidence.
    from pcb_native import from_database
    from designlab.board_link import compact
    try:
        doc['_boardConnectivity'] = compact(from_database(data))
    except (ValueError, KeyError, TypeError, IndexError, OverflowError, OSError) as exc:
        doc.setdefault('importWarnings', []).append('PCB 交叉核对未完成。'+str(exc)[:180])
    return doc

