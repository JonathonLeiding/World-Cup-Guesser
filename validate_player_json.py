#!/usr/bin/env python3
"""Validate World Cup Guesser players.json for common data issues."""
import json, sys, re, unicodedata
from collections import Counter, defaultdict

def norm(s):
    s=unicodedata.normalize('NFKD', s or '')
    s=''.join(ch for ch in s if not unicodedata.combining(ch))
    s=s.lower()
    s=re.sub(r'[^a-z0-9]+','-',s).strip('-')
    return s

path=sys.argv[1] if len(sys.argv)>1 else 'players.json'
data=json.load(open(path, encoding='utf-8'))
ids=[p.get('id','') for p in data]
names=[p.get('name','') for p in data]
issues=[]
for val,cnt in Counter(ids).items():
    if cnt>1: issues.append(f'DUPLICATE ID: {val} appears {cnt} times')
for val,cnt in Counter([norm(n) for n in names]).items():
    if cnt>1: issues.append(f'DUPLICATE NAME-ish: {val} appears {cnt} times')
for p in data:
    sid=norm(p.get('id',''))
    sname=norm(p.get('name',''))
    if sname and sid and sname not in sid and sid not in sname:
        issues.append(f'ID/NAME MISMATCH: id={p.get("id")} name={p.get("name")}')
    if not p.get('imageUrl'):
        issues.append(f'MISSING imageUrl: {p.get("name")}')
    if p.get('height') in (None,''):
        issues.append(f'MISSING height: {p.get("name")}')
    if not p.get('careerPath'):
        issues.append(f'MISSING careerPath: {p.get("name")}')

print('\n'.join(issues[:5000]))
print(f'\nTotal players: {len(data)}')
print(f'Total issues: {len(issues)}')
