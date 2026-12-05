"""Read native outcomes for exact forwarded bodies, without modifying Messages."""
from dataclasses import dataclass
import base64
import json
from pathlib import Path
import sqlite3
import subprocess
from app_paths import RESOURCE_ROOT


class ReceiptUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Receipt:
    state: str
    guid: str | None = None
    matches: int = 0
    error: int | None = None


def handles(recipient):
    value=recipient.strip().lower()
    if value.startswith('+'):
        result=[value,value[1:]]
        if value.startswith('+86'):result.append(value[3:])
        return result
    return [value]


def decode_bodies(values):
    try:
        result=subprocess.run([str(RESOURCE_ROOT/'tools/decode-message-body')],
            input=json.dumps([base64.b64encode(v).decode() for v in values]),
            capture_output=True,text=True,timeout=5)
        decoded=json.loads(result.stdout) if result.returncode==0 else None
        if not isinstance(decoded,list) or len(decoded)!=len(values):raise ValueError()
        return decoded
    except (OSError,ValueError,subprocess.TimeoutExpired):
        raise ReceiptUnavailable('body_decode_unavailable') from None


class Reader:
    def __init__(self,path=None):
        self.path=Path(path) if path else Path.home()/'Library/Messages/chat.db'
        self.db=None

    def __enter__(self):
        try:
            self.db=sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)
            self.db.row_factory=sqlite3.Row
            self.db.execute('PRAGMA query_only=ON')
            self.columns={r['name'] for r in self.db.execute('PRAGMA table_info(message)')}
            required={'guid','is_from_me','service','handle_id','error'}
            if not required<=self.columns or not {'text','attributedBody'}&self.columns:
                raise ReceiptUnavailable('unsupported_schema')
            if not {'is_delivered','date_delivered','date_read'}&self.columns:
                raise ReceiptUnavailable('unsupported_schema')
            return self
        except sqlite3.Error as exc:
            self.close()
            code=getattr(exc,'sqlite_errorcode',None)
            raise ReceiptUnavailable('permission_required' if code in
                (sqlite3.SQLITE_CANTOPEN,sqlite3.SQLITE_AUTH,sqlite3.SQLITE_PERM) else 'database_unavailable') from None
        except ReceiptUnavailable:
            self.close();raise

    def close(self):
        if self.db is not None:self.db.close();self.db=None

    def __exit__(self,*_):self.close()

    def lookup(self,recipient,body):
        """Require exact body + recipient + outgoing iMessage; exclude received echoes."""
        aliases=handles(recipient)
        flags=[c for c in ('is_delivered','date_delivered','date_read') if c in self.columns]
        fields=['guid','error']+flags+[c for c in ('text','attributedBody') if c in self.columns]
        conditions=[];params=list(aliases)
        if 'text' in self.columns:
            conditions.append('m.text=?');params.append(body)
        if 'attributedBody' in self.columns:
            for encoding in ('utf-8','utf-16-le','utf-16-be'):
                conditions.append('instr(m.attributedBody,?)>0');params.append(body.encode(encoding))
        try:
            rows=self.db.execute('SELECT '+','.join('m.'+c for c in fields)+
                ' FROM message m JOIN handle h ON h.ROWID=m.handle_id '
                "WHERE m.is_from_me=1 AND m.service='iMessage' AND lower(h.id) IN ("+
                ','.join('?' for _ in aliases)+') AND ('+' OR '.join(conditions)+') '
                'ORDER BY m.ROWID DESC LIMIT 20',params).fetchall()
        except sqlite3.Error:raise ReceiptUnavailable('database_unavailable') from None
        exact=[r for r in rows if 'text' in self.columns and r['text']==body]
        archived=[r for r in rows if r not in exact and 'attributedBody' in self.columns and r['attributedBody']]
        if archived:
            decoded=decode_bodies([r['attributedBody'] for r in archived])
            if any(text is None for text in decoded):raise ReceiptUnavailable('body_decode_unavailable')
            exact.extend(r for r,text in zip(archived,decoded) if text==body)
        rows=exact
        if not rows:return Receipt('not_found')
        delivered=[r for r in rows if any(r[c] and r[c]>0 for c in flags)]
        selected=delivered[0] if delivered else next((r for r in rows if not r['error']),rows[0])
        state='delivered' if delivered else ('failed' if all(r['error'] for r in rows) else 'pending')
        guid=selected['guid'] if isinstance(selected['guid'],str) and len(selected['guid'])<=160 else None
        error=selected['error'] if type(selected['error']) is int and selected['error'] else None
        return Receipt(state,guid,len(rows),error)
