from __future__ import annotations

import json
import math
import re
import struct
from .models import InputError, PRIMITIVES, finding
from .schema_loader import load
from . import schema_rules, layout

FORMATS = {'char': 'B', 'int8': 'b', 'uint8': 'B', 'int16': 'h', 'uint16': 'H', 'int32': 'i', 'uint32': 'I', 'int64': 'q', 'uint64': 'Q', 'float': 'f', 'double': 'd'}


def _is_constant_only(node, types, seen=()):
    if node.tag in ('field', 'ref'):
        name = node.get('type')
        if name in seen:
            return False
        if name in types and types[name].tag in ('composite', 'ref', 'field'):
            return _is_constant_only(types[name], types, seen + (name,))
    if node.tag == 'composite':
        members = [c for c in node if c.tag in ('field', 'type', 'ref', 'composite', 'enum', 'set')]
        return bool(members) and all(_is_constant_only(c, types, seen) for c in members)
    return layout.effective_presence(node, types) == 'constant'


def check_schema_text(text, file='<schema>'):
    root, types = load(text)
    return schema_rules.check(root, types, file) + layout.check(root, types, file)


def decode_composite(node, types, raw, byte_order='littleEndian', offset=0):
    positions, width, _ = layout.positions(node, types)
    if len(raw) < offset + width:
        raise InputError('short composite')
    result = {}
    endian = '<' if byte_order == 'littleEndian' else '>'
    for child in node:
        if child.tag not in ('type', 'ref'):
            continue
        base = child
        attrs = {}
        while base.tag == 'ref':
            attrs = dict(base.attrib, **attrs)
            name = base.get('type')
            if name not in types:
                import xml.etree.ElementTree as ET
                base = ET.Element('type', {'primitiveType': name})
                break
            base = types[name]
        attrs = dict(base.attrib, **attrs)
        primitive = attrs.get('primitiveType')
        if primitive not in FORMATS:
            continue
        if attrs.get('presence', 'required') == 'constant':
            result[child.get('name')] = base.get('value', base.text)
            continue
        length = int(attrs.get('length', '1'))
        pos = offset + positions[child.get('name')]
        values = struct.unpack_from(endian + str(length) + FORMATS[primitive], raw, pos)
        if primitive == 'char':
            value = bytes(values).rstrip(b'\0').decode('ascii') if length != 1 else chr(values[0])
        else:
            value = values[0] if length == 1 else list(values)
        result[child.get('name')] = value
    return result


def parse_case(text):
    def reject(value):
        raise InputError('invalid JSON constant: ' + value)
    try:
        return json.loads(text, parse_constant=reject)
    except (ValueError, TypeError) as exc:
        raise InputError('invalid JSON: %s' % exc) from exc


def check_case_data(root, types, case, file='<case>'):
    if not isinstance(case, dict) or set(case) - {'framing', 'hex', 'decoder_version', 'stated'}:
        raise InputError('invalid case keys or type')
    if case.get('framing') not in ('sofh', 'none'):
        raise InputError('invalid framing')
    value = case.get('hex')
    if not isinstance(value, str) or not re.fullmatch(r'[0-9A-Fa-f]*', value) or len(value) % 2:
        raise InputError('invalid hex')
    stated = case.get('stated', {})
    if not isinstance(stated, dict) or set(stated) - {'header', 'offsets', 'fields', 'groups', 'group_dimensions', 'data', 'skipped_bytes'}:
        raise InputError('invalid stated keys or type')
    def validate_stated(obj, group=False):
        allowed = {'fields', 'groups', 'group_dimensions', 'data'} if group else {'header', 'offsets', 'fields', 'groups', 'group_dimensions', 'data', 'skipped_bytes'}
        if not isinstance(obj, dict) or set(obj) - allowed:
            raise InputError('invalid stated keys or type')
        for key in allowed - {'skipped_bytes'}:
            if key in obj and not isinstance(obj[key], dict):
                raise InputError('invalid stated ' + key)
        for key in ('header', 'offsets'):
            for value in obj.get(key, {}).values():
                if not isinstance(value, int) or isinstance(value, bool):
                    raise InputError('invalid stated ' + key)
        for value in obj.get('group_dimensions', {}).values():
            if not isinstance(value, dict) or any(not isinstance(v, int) or isinstance(v, bool) for v in value.values()):
                raise InputError('invalid group dimensions')
        for value in obj.get('data', {}).values():
            if value is not None and (not isinstance(value, str) or not re.fullmatch(r'[0-9A-Fa-f]*', value) or len(value) % 2):
                raise InputError('invalid data hex')
        for entries in obj.get('groups', {}).values():
            if not isinstance(entries, list):
                raise InputError('invalid group entries')
            for entry in entries:
                validate_stated(entry, True)
        value = obj.get('skipped_bytes')
        if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
            raise InputError('invalid skipped bytes')
        def no_bool(value):
            if isinstance(value, bool):
                raise InputError('invalid boolean value')
            if isinstance(value, dict):
                for v in value.values(): no_bool(v)
            if isinstance(value, list):
                for v in value: no_bool(v)
        no_bool(obj.get('fields', {}))
    validate_stated(stated)
    version = case.get('decoder_version')
    if version is not None and (not isinstance(version, int) or isinstance(version, bool)):
        raise InputError('invalid decoder version')
    raw = bytes.fromhex(value)
    header = types.get('messageHeader')
    rule_errors = schema_rules.check(root, types, file)
    if header is None or any('header' in str(f.expected).lower() or f.expected == 'littleEndian or bigEndian' or f.expected == 'messageHeader' for f in rule_errors):
        return []
    width = layout.size(header, types)
    start = 6 if case['framing'] == 'sofh' else 0
    if len(raw) < start + width:
        raise InputError('message shorter than header')
    out = []
    def add(check, expected, actual):
        out.append(finding(file, check, expected, actual))
    if start:
        length, encoding = struct.unpack_from('>IH', raw)
        expected_encoding = 0xeb50 if root.get('byteOrder', 'littleEndian') == 'littleEndian' else 0x5be0
        if length != len(raw):
            add('decode', len(raw), length)
        if encoding != expected_encoding:
            add('decode', expected_encoding, encoding)
    decoded = decode_composite(header, types, raw, root.get('byteOrder', 'littleEndian'), start)
    for key, actual in stated.get('header', {}).items():
        expected = width if key == 'headerLength' else decoded.get(key)
        if actual != expected:
            add('layout', expected, actual)
    if root.get('id') is not None and decoded.get('schemaId') != int(root.get('id')):
        add('decode', int(root.get('id')), decoded.get('schemaId'))
    messages = [n for n in root if n.tag == 'message' and int(n.get('id', '-1')) == decoded.get('templateId')]
    if not messages:
        add('decode', 'known templateId', decoded.get('templateId'))
        return out
    message = messages[0]
    positions, block, _ = layout.positions(message, types)
    for key, actual in stated.get('offsets', {}).items():
        if actual != positions.get(key):
            add('layout', positions.get(key), actual)
    block_length = decoded.get('blockLength', 0)
    body = start + width
    wire_version = decoded.get('version', 0)
    schema_version = int(root.get('version', '0'))
    decoder_version = version if version is not None else schema_version
    active = min(wire_version, decoder_version)
    fields = [child for child in message if child.tag == 'field']
    stated_fields = stated.get('fields', {})
    if not isinstance(stated_fields, dict):
        raise InputError('invalid stated fields')
    required = max((positions[f.get('name')] + layout.size(f, types) for f in fields
                    if layout.effective_presence(f, types) != 'constant' and int(f.get('sinceVersion', '0')) <= wire_version), default=0)
    if wire_version >= schema_version:
        required = max(required, block)
    if block_length < required:
        add('decode', 'blockLength >= %d' % required, block_length)
    if wire_version > decoder_version:
        newer = any(layout.effective_presence(f, types) != 'constant' and int(f.get('sinceVersion', '0')) > decoder_version for f in fields)
        known = max((positions[f.get('name')] + layout.size(f, types) for f in fields
                     if layout.effective_presence(f, types) != 'constant' and int(f.get('sinceVersion', '0')) <= decoder_version), default=0) if newer else block
        if block_length < known and known != required:
            add('version-skip', 'blockLength >= %d' % known, block_length)
        skipped = max(0, block_length - known)
    else:
        skipped = 0
    if 'skipped_bytes' in stated and stated['skipped_bytes'] != skipped and not (stated['skipped_bytes'] is None and skipped == 0):
        add('version-skip', skipped, stated['skipped_bytes'])
    endian = '<' if root.get('byteOrder', 'littleEndian') == 'littleEndian' else '>'

    def resolved(node):
        attrs = {}
        while node.tag in ('field', 'ref'):
            attrs = dict(node.attrib, **attrs)
            name = node.get('type')
            if name in types:
                node = types[name]
            else:
                import xml.etree.ElementTree as ET
                node = ET.Element('type', {'primitiveType': name})
        return node, dict(node.attrib, **attrs)

    def decode_value(node, pos, limit):
        base, attrs = resolved(node)
        presence = attrs.get('presence', 'required')
        if base.tag == 'composite':
            positions2, _, _ = layout.positions(base, types)
            return {c.get('name'): decode_value(c, pos + positions2[c.get('name')], limit) for c in base if c.get('name') in positions2}
        if base.tag in ('enum', 'set'):
            if base.tag == 'enum' and presence == 'constant':
                value_ref = (attrs.get('valueRef') or '').strip()
                parts = value_ref.split('.', 1) if '.' in value_ref else None
                if parts is None or parts[0] != base.get('name'):
                    add('decode', 'valid constant enum valueRef', value_ref or None)
                    return None
                for child in base:
                    if child.tag == 'validValue' and child.get('name') == parts[1]:
                        if int(child.get('sinceVersion', '0')) > active:
                            add('version-skip', 'enum value known at version %d' % active, parts[1])
                            return None
                        return child.get('name')
                add('decode', 'known enum value', value_ref)
                return None
            name = base.get('encodingType')
            import xml.etree.ElementTree as ET
            encoding = types.get(name)
            if encoding is None:
                encoding = ET.Element('type', {'primitiveType': name})
            _, enc_attrs = resolved(encoding)
            enc_prim = enc_attrs.get('primitiveType')
            enc_size = PRIMITIVES[enc_prim][0]
            if pos + enc_size > limit:
                raise ValueError('incomplete field')
            wire = struct.unpack_from(endian + FORMATS[enc_prim], raw, pos)[0]
            if presence == 'optional':
                null_str = attrs.get('nullValue', enc_attrs.get('nullValue'))
                null_val = schema_rules.number(null_str, enc_prim) if null_str is not None else PRIMITIVES[enc_prim][5]
                if null_val is not None and wire == null_val:
                    return None
            shown = chr(wire) if enc_prim == 'char' and wire < 128 else wire
            if base.tag == 'enum':
                for child in base:
                    if child.tag == 'validValue' and schema_rules.number(child.text or '', enc_prim) == wire:
                        # A value added after the active version is unknown to this decode.
                        if int(child.get('sinceVersion', '0')) > active:
                            add('version-skip', 'enum value known at version %d' % active, shown)
                            return None
                        return child.get('name')
                add('decode', 'known enum value', shown)
                return None
            names = []
            for c in sorted(base, key=lambda c: int(c.text or '0')):
                if c.tag != 'choice' or not wire & (1 << int(c.text)):
                    continue
                if int(c.get('sinceVersion', '0')) > active:
                    add('version-skip', 'set choice known at version %d' % active, c.get('name'))
                    continue
                names.append(c.get('name'))
            return names
        primitive = attrs.get('primitiveType')
        if primitive not in FORMATS:
            return None
        count = int(attrs.get('length', '1'))
        if presence == 'constant':
            text = attrs.get('value', base.text or '')
            if primitive == 'char': return text
            try: return schema_rules.number(text, primitive)
            except (ValueError, InputError): return text
        size = PRIMITIVES[primitive][0] * count
        if pos + size > limit:
            raise ValueError('incomplete field')
        values = struct.unpack_from(endian + str(count) + FORMATS[primitive], raw, pos)
        null = schema_rules.number(attrs['nullValue'], primitive) if 'nullValue' in attrs else PRIMITIVES[primitive][5]
        if count == 1 and presence == 'optional' and ((primitive in ('float', 'double') and math.isnan(values[0])) or (null is not None and values[0] == null)):
            return None
        if primitive == 'char':
            try: return bytes(values).rstrip(b'\0').decode('ascii') if count != 1 else bytes(values).decode('ascii')
            except UnicodeDecodeError:
                add('decode', 'ASCII character', list(values))
                return None
        return values[0] if count == 1 else list(values)

    def validate_value(node, value):
        if value is None:
            return
        base, attrs = resolved(node)
        if base.tag == 'composite':
            if not isinstance(value, dict):
                raise InputError('invalid composite value')
            members = {c.get('name'): c for c in base}
            if set(value) - set(members):
                raise InputError('invalid composite members')
            for name, item in value.items():
                validate_value(members[name], item)
        elif base.tag == 'enum':
            if not isinstance(value, str):
                raise InputError('invalid enum value')
        elif base.tag == 'set':
            if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
                raise InputError('invalid set value')
        else:
            primitive = attrs.get('primitiveType')
            count = int(attrs.get('length', '1'))
            if primitive == 'char':
                valid = isinstance(value, str)
            else:
                values = value if count != 1 and isinstance(value, list) else [value]
                valid = (count == 1 or isinstance(value, list)) and all(
                    isinstance(v, (int, float) if primitive in ('float', 'double') else int)
                    and not isinstance(v, bool) for v in values)
            if not valid:
                raise InputError('invalid stated field value')

    def validate_body(parent, supplied):
        fields = {c.get('name'): c for c in parent if c.tag == 'field'}
        for name, value in supplied.get('fields', {}).items():
            if name not in fields:
                raise InputError('unknown stated field: ' + name)
            validate_value(fields[name], value)
        groups = {c.get('name'): c for c in parent if c.tag == 'group'}
        for name, entries in supplied.get('groups', {}).items():
            if name not in groups:
                raise InputError('unknown stated group: ' + name)
            for entry in entries:
                validate_body(groups[name], entry)
        for name in supplied.get('group_dimensions', {}):
            if name not in groups:
                raise InputError('unknown stated group dimension: ' + name)
        datas = {c.get('name'): c for c in parent if c.tag == 'data'}
        for name in supplied.get('data', {}):
            if name not in datas:
                raise InputError('unknown stated data: ' + name)

    validate_body(message, stated)
    if body + block_length > len(raw):
        add('decode', 'complete root block', len(raw) - body)
        return out

    def matches_value(node, actual, expected, pos):
        base, attrs = resolved(node)
        if actual is None or expected is None:
            return actual is expected
        if base.tag == 'composite':
            if set(actual) != set(expected):
                return False
            offsets, _, _ = layout.positions(base, types)
            return all(matches_value(c, actual[c.get('name')], expected[c.get('name')],
                                     pos + offsets[c.get('name')])
                       for c in base if c.get('name') in offsets)
        primitive = attrs.get('primitiveType')
        if base.tag == 'type' and primitive in ('float', 'double') and attrs.get('presence', 'required') != 'constant':
            count = int(attrs.get('length', '1'))
            values = [actual] if count == 1 else actual
            if len(values) != count:
                return False
            try:
                packed = struct.pack(endian + str(count) + FORMATS[primitive], *values)
                return packed == raw[pos:pos + PRIMITIVES[primitive][0] * count]
            except (OverflowError, struct.error):
                return False
        return actual == expected

    def check_bounds(node, value):
        if value is None:
            return
        base, attrs = resolved(node)
        if base.tag == 'composite' and isinstance(value, dict):
            members = {c.get('name'): c for c in base}
            for k, v in value.items():
                if k in members:
                    check_bounds(members[k], v)
            return
        if base.tag != 'type' or attrs.get('presence', 'required') == 'constant':
            return
        primitive = attrs.get('primitiveType')
        if primitive not in PRIMITIVES:
            return
        items = [ord(ch) for ch in value] if primitive == 'char' and isinstance(value, str) else (value if isinstance(value, list) else [value])
        for attr, op in (('minValue', lambda x, b: x >= b), ('maxValue', lambda x, b: x <= b)):
            if attrs.get(attr) is None:
                continue
            try:
                bound = schema_rules.number(attrs[attr], primitive)
            except (ValueError, InputError):
                continue
            for item in items:
                if isinstance(item, (int, float)) and not isinstance(item, bool):
                    if (isinstance(item, float) and math.isnan(item)) or not op(item, bound):
                        add('decode', attr + ' ' + attrs[attr], value)
                        break

    def compare_fields(parent, at, block_len, supplied):
        offsets, _, _ = layout.positions(parent, types)
        for field in parent:
            if field.tag != 'field': continue
            name = field.get('name')
            actual = supplied.get(name)
            if int(field.get('sinceVersion', '0')) > active:
                if name in supplied and actual is not None: add('version-skip', None, actual)
                continue
            try:
                expected = decode_value(field, at + offsets[name], at + block_len)
            except (ValueError, struct.error):
                add('decode', 'complete field ' + name, block_len)
                continue
            check_bounds(field, expected)
            if name in supplied and not matches_value(field, actual, expected, at + offsets[name]):
                add('decode', expected, actual)

    def check_count_bounds(node, value):
        # Malformed bounds already have a schema-rules finding; skip them here.
        _, attrs = resolved(node)
        for attr, op in (('minValue', lambda x, y: x >= y), ('maxValue', lambda x, y: x <= y)):
            if attrs.get(attr) is None:
                continue
            try:
                bound = schema_rules.number(attrs[attr], attrs.get('primitiveType'))
            except (ValueError, InputError):
                continue
            if not op(value, bound):
                add('decode', attr + ' ' + attrs[attr], value)

    incomplete_schema = False

    def body_walk(parent, at, block_len, supplied, skip=False):
        nonlocal incomplete_schema
        if not skip:
            compare_fields(parent, at, block_len, supplied.get('fields', {}))
        cursor = at + block_len
        for child in parent:
            if child.tag not in ('group', 'data'): continue
            name = child.get('name')
            provided = None if skip else supplied.get('groups' if child.tag == 'group' else 'data', {}).get(name)
            since = int(child.get('sinceVersion', '0'))
            if since > wire_version:
                if not skip and ((child.tag == 'data' and provided is not None) or (child.tag == 'group' and provided not in (None, []))):
                    add('version-skip', None, provided)
                continue
            child_skip = skip or since > decoder_version
            if not skip and since > decoder_version:
                if (child.tag == 'data' and provided is not None) or (child.tag == 'group' and provided not in (None, [])):
                    add('version-skip', None, provided)
            if child.tag == 'group':
                dimension = types.get(child.get('dimensionType', 'groupSizeEncoding'))
                if dimension is None or dimension.tag != 'composite':
                    incomplete_schema = True
                    continue
                width2 = layout.size(dimension, types)
                if cursor + width2 > len(raw):
                    add('decode', 'complete group dimension', len(raw) - cursor)
                    return len(raw)
                dim = decode_composite(dimension, types, raw, root.get('byteOrder', 'littleEndian'), cursor)
                cursor += width2
                if not child_skip:
                    for key, value in supplied.get('group_dimensions', {}).get(name, {}).items():
                        if dim.get(key) != value: add('decode', dim.get(key), value)
                count, entry_size = dim.get('numInGroup', 0), dim.get('blockLength', 0)
                if (not isinstance(count, int) or isinstance(count, bool) or count < 0
                        or not isinstance(entry_size, int) or isinstance(entry_size, bool) or entry_size < 0):
                    add('decode', 'non-negative integer group dimension', {'numInGroup': count, 'blockLength': entry_size})
                    return len(raw)
                if not child_skip:
                    for member in dimension:
                        if member.get('name') == 'numInGroup':
                            check_count_bounds(member, count)
                    if provided is not None and len(provided) != count: add('decode', count, len(provided))
                g_offsets, g_block, _ = layout.positions(child, types)
                g_fields = [f for f in child if f.tag == 'field']
                g_wire_fields = [f for f in g_fields if int(f.get('sinceVersion', '0')) <= wire_version]
                g_wire_required = max((g_offsets[f.get('name')] + layout.size(f, types) for f in g_wire_fields
                                       if layout.effective_presence(f, types) != 'constant'), default=0)
                if wire_version >= schema_version:
                    g_wire_required = max(g_wire_required, g_block)
                has_nested = any(c.tag in ('group', 'data') and int(c.get('sinceVersion', '0')) <= wire_version for c in child)
                constant_only = (bool(g_wire_fields) and g_wire_required == 0 and not has_nested
                                 and all(_is_constant_only(f, types) for f in g_wire_fields))
                if count > 0 and entry_size < g_wire_required:
                    add('decode', 'group blockLength >= %d' % g_wire_required, entry_size)
                    return len(raw)
                if count > 0 and entry_size == 0 and not has_nested and not constant_only:
                    add('decode', 'non-zero group entry size', entry_size)
                    return len(raw)
                if count > 0 and entry_size == 0 and constant_only:
                    if not child_skip:
                        if provided:
                            for i in range(min(count, len(provided))):
                                body_walk(child, cursor, 0, provided[i], skip=False)
                        else:
                            body_walk(child, cursor, 0, {}, skip=False)
                    continue
                remaining = len(raw) - cursor
                if count > 0 and (count * entry_size > remaining or (entry_size == 0 and count > remaining)):
                    add('decode', 'complete group entry', remaining)
                    return len(raw)
                for i in range(count):
                    if cursor + entry_size > len(raw):
                        add('decode', 'complete group entry', len(raw) - cursor)
                        return len(raw)
                    before = cursor
                    entry_supplied = {} if child_skip else (provided[i] if provided is not None and i < len(provided) else {})
                    cursor = body_walk(child, cursor, entry_size, entry_supplied, skip=child_skip)
                    if cursor <= before:
                        add('decode', 'non-zero group entry progress', cursor - before)
                        return len(raw)
            else:
                composite = types.get(child.get('type'))
                if composite is None or composite.tag != 'composite':
                    incomplete_schema = True
                    continue
                length_node = next((c for c in composite if c.get('name') == 'length'), None)
                var_node = next((c for c in composite if c.get('name') == 'varData'), None)
                if length_node is None or var_node is None:
                    incomplete_schema = True
                    continue
                comp_positions, comp_width, _ = layout.positions(composite, types)
                if 'length' not in comp_positions or 'varData' not in comp_positions:
                    incomplete_schema = True
                    continue
                len_pos = comp_positions['length']
                var_pos = comp_positions['varData']
                len_size = layout.size(length_node, types)
                if cursor + len_pos + len_size > len(raw):
                    add('decode', 'complete data length', len(raw) - cursor)
                    return len(raw)
                length = decode_value(length_node, cursor + len_pos, len(raw))
                if not isinstance(length, int) or isinstance(length, bool) or length < 0:
                    add('decode', 'non-null unsigned data length', length)
                    return len(raw)
                if not child_skip:
                    check_count_bounds(length_node, length)
                payload_start = cursor + var_pos
                payload_end = payload_start + length
                section_end = max(cursor + comp_width, payload_end)
                if section_end > len(raw):
                    add('decode', 'complete data', len(raw) - cursor)
                    return len(raw)
                expected = raw[payload_start:payload_end].hex()
                if not child_skip and name in supplied.get('data', {}) and (provided is None or provided.lower() != expected):
                    add('decode', expected, provided)
                cursor = section_end
        return cursor
    end = body_walk(message, body, block_length, stated)
    if wire_version <= decoder_version and not incomplete_schema and end < len(raw):
        add('decode', 'no trailing bytes', len(raw) - end)
    return out
