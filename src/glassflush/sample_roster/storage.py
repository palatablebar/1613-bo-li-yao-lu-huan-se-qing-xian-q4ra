"""已发布取样单的不可变归档与只追加签样回执。

取样单一经发布即冻结，迟到记录只进入后续排班，不回写已发布版本；
签样回执单独成表、只追加，且只能落在已发布时点上，禁止改点或补到未排程时点。
"""
from contextlib import contextmanager
from pathlib import Path
from sqlite3 import Connection, connect

from .contracts import Receipt

SCHEMA = '''
CREATE TABLE IF NOT EXISTS roster_versions (
    revision INTEGER PRIMARY KEY CHECK(revision>0),
    identifier TEXT UNIQUE NOT NULL,
    data TEXT NOT NULL,
    model TEXT NOT NULL,
    source TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sample_receipts (
    revision INTEGER NOT NULL,
    key TEXT NOT NULL,
    seq INTEGER NOT NULL,
    at INTEGER NOT NULL,
    received_day INTEGER NOT NULL,
    PRIMARY KEY (revision, key, seq),
    FOREIGN KEY (revision) REFERENCES roster_versions(revision)
);
'''


class RosterArchive:
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.database = directory / 'roster.sqlite3'

    @contextmanager
    def linked(self):
        session: Connection = connect(self.database, timeout=8, isolation_level=None)
        try:
            session.execute('PRAGMA busy_timeout=8000')
            session.execute('PRAGMA foreign_keys=ON')
            session.executescript(SCHEMA)
            yield session
        finally:
            session.close()

    def head_revision(self) -> int:
        with self.linked() as db:
            row = db.execute('SELECT COALESCE(MAX(revision),0) FROM roster_versions').fetchone()
            return row[0]

    def write_roster(self, identifier: str, canonical: str, model: str, source: str,
                     expected: int) -> int:
        if type(expected) is not int or expected < 0:
            raise ValueError('发布需提供最近可见版号')
        with self.linked() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                actual, = db.execute('SELECT COALESCE(MAX(revision),0) FROM roster_versions').fetchone()
                if expected != actual:
                    raise StaleRoster(expected, actual)
                existing = db.execute('SELECT revision FROM roster_versions WHERE identifier=?',
                                      (identifier,)).fetchone()
                if existing:
                    db.commit()
                    return existing[0]
                next_revision = actual + 1
                db.execute('INSERT INTO roster_versions VALUES(?,?,?,?,?)',
                           (next_revision, identifier, canonical, model, source))
                db.commit()
                return next_revision
            except Exception:
                db.rollback()
                raise

    def load(self, revision: int) -> str | None:
        with self.linked() as db:
            row = db.execute('SELECT data FROM roster_versions WHERE revision=?', (revision,)).fetchone()
            return row[0] if row else None

    def identifier(self, revision: int) -> str | None:
        with self.linked() as db:
            row = db.execute('SELECT identifier FROM roster_versions WHERE revision=?',
                             (revision,)).fetchone()
            return row[0] if row else None

    def history(self, limit: int = 30) -> list[dict]:
        with self.linked() as db:
            rows = db.execute('SELECT revision,identifier,model,source FROM roster_versions '
                              'ORDER BY revision DESC LIMIT ?', (limit,)).fetchall()
        return [dict(revision=r, identifier=i, model_hash=m, source_sha256=s) for r, i, m, s in rows]

    def receipts(self, revision: int) -> tuple[Receipt, ...]:
        with self.linked() as db:
            rows = db.execute('SELECT key,seq,at,received_day FROM sample_receipts '
                              'WHERE revision=? ORDER BY key,seq', (revision,)).fetchall()
        return tuple(Receipt(*row) for row in rows)

    def sign(self, revision: int, receipt: Receipt) -> None:
        with self.linked() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                row = db.execute('SELECT data FROM roster_versions WHERE revision=?',
                                 (revision,)).fetchone()
                if not row:
                    raise UnknownRoster(revision)
                planned = self._planned_points(row[0], receipt.key)
                if planned is None:
                    raise UnknownOrder(receipt.key)
                if receipt.seq not in planned:
                    raise PointNotPlanned(receipt.key, receipt.seq)
                dup = db.execute('SELECT 1 FROM sample_receipts WHERE revision=? AND key=? AND seq=?',
                                 (revision, receipt.key, receipt.seq)).fetchone()
                if dup:
                    raise ReceiptClosed(receipt.key, receipt.seq)
                db.execute('INSERT INTO sample_receipts VALUES(?,?,?,?,?)',
                           (revision, receipt.key, receipt.seq, receipt.at, receipt.received_day))
                db.commit()
            except Exception:
                db.rollback()
                raise

    @staticmethod
    def _planned_points(coded: str, key: str) -> set[int] | None:
        from json import loads
        payload = loads(coded)
        order = next((item for item in payload['orders'] if item['key'] == key), None)
        if order is None:
            return None
        return {point['seq'] for point in order['points']}


class StaleRoster(ValueError):
    def __init__(self, expected: int, actual: int):
        super().__init__('最新取样单已变更，请重新预览后发布')
        self.expected = expected
        self.actual = actual


class UnknownRoster(ValueError):
    pass


class UnknownOrder(ValueError):
    pass


class PointNotPlanned(ValueError):
    def __init__(self, key: str, seq: int):
        super().__init__(f'{key} 第 {seq} 点不在已发布取样单内，禁止改点或补点')
        self.key = key
        self.seq = seq


class ReceiptClosed(ValueError):
    def __init__(self, key: str, seq: int):
        super().__init__(f'{key} 第 {seq} 点已签样，不能重复签样或改点')
        self.key = key
        self.seq = seq
