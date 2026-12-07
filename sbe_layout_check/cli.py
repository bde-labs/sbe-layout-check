from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from .models import InputError
from .schema_loader import load
from .schema_rules import check as check_rules
from .layout import check as check_layout
from .decoder import parse_case, check_case_data


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--json', action='store_true')
    parser.add_argument('schema')
    parser.add_argument('cases', nargs='*')
    args = parser.parse_args(argv)
    try:
        with open(args.schema, encoding='utf-8') as source:
            root, types = load(source.read())
        findings = check_rules(root, types, args.schema) + check_layout(root, types, args.schema)
        for path in args.cases:
            with open(path, encoding='utf-8') as source:
                case = parse_case(source.read())
            findings.extend(check_case_data(root, types, case, path))
    except (InputError, OSError, UnicodeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({'schema': args.schema, 'cases': args.cases, 'ok': not findings, 'finding_count': len(findings), 'findings': [asdict(f) for f in findings]}))
    else:
        for item in findings:
            print('%s: %s %s: %s' % (item.file, item.check_id, item.severity, item.message))
    return 1 if findings else 0
