"""Local operator CLI for private AI service clients; never model-selected identity.

A cryptographic random API key is emitted once to a private output file. The
registry retains only its digest and explicit grants. Registry changes are atomic
and serialized; no unauthenticated HTTP key-management surface is created.
"""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
from ai_center.auth import Registry


@contextmanager
def edit_registry(path):
    """Lock and atomically replace a private registry; fail rather than weaken modes.

    path is outside Git; yields a mutable list of metadata. File and parent fsync
    make changes durable before returning. Exceptions leave the old registry intact.
    No plaintext key is written to this list and no model/network call occurs.
    """
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    fd=os.open(str(path)+'.lock',os.O_RDWR|os.O_CREAT,0o600)
    with os.fdopen(fd,'a+') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        previous=path.stat() if path.exists() else None
        rows=Registry(path).rows() if previous is not None else []
        yield rows
        temp=path.with_suffix('.tmp')
        fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        if previous is not None and os.geteuid()==0:os.fchown(fd,previous.st_uid,previous.st_gid)
        with os.fdopen(fd,'w') as out:
            json.dump(rows,out,indent=2);out.flush();os.fsync(out.fileno())
        os.replace(temp,path)
        directory=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(directory)
        finally:os.close(directory)


def main():
    """Provision/update/revoke clients from explicit operator arguments.

    create requires a new private --key-file and writes the raw key only there.
    update/revoke select an existing key by digest, never by plaintext credentials.
    Errors abort; credentials are not printed. No Odoo identity is implied.
    """
    parser=argparse.ArgumentParser()
    parser.add_argument('--registry',type=Path,required=True)
    sub=parser.add_subparsers(dest='command',required=True)
    create=sub.add_parser('create')
    create.add_argument('--tenant',required=True);create.add_argument('--subject',required=True)
    create.add_argument('--roles',required=True);create.add_argument('--companies',required=True)
    create.add_argument('--key-file',type=Path,required=True)
    create.add_argument('--expires-at',type=float)
    for name in ('update','revoke'):
        command=sub.add_parser(name);command.add_argument('--digest',required=True)
        if name=='update':
            command.add_argument('--roles',required=True);command.add_argument('--companies',required=True)
    args=parser.parse_args()
    if args.command=='create':
        key=secrets.token_urlsafe(48)
        fd=os.open(args.key_file,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        try:
            with os.fdopen(fd,'w') as out:out.write(key+'\n');out.flush();os.fsync(out.fileno())
            with edit_registry(args.registry) as rows:
                rows.append(dict(key_digest=hashlib.sha256(key.encode()).hexdigest(),tenant_id=args.tenant,subject_id=args.subject,
                                 role_ids=args.roles.split(','),allowed_company_ids=args.companies.split(','),enabled=True,
                                 credential_expires_at=args.expires_at,authorization_revision=1))
        except BaseException:
            args.key_file.unlink(missing_ok=True);raise
    else:
        with edit_registry(args.registry) as rows:
            row=next((r for r in rows if r['key_digest']==args.digest),None)
            if row is None:raise SystemExit('Unknown credential digest')
            if args.command=='revoke':row['enabled']=False
            else:row.update(role_ids=args.roles.split(','),allowed_company_ids=args.companies.split(','))
            row['authorization_revision']+=1


if __name__=='__main__':main()
