from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from .models import InputError, PRIMITIVES

STRUCTURAL = {'id', 'version', 'length', 'offset', 'blockLength', 'sinceVersion'}


def integer(raw: str) -> int:
    if not re.fullmatch(r'-?[0-9]+', raw.strip()):
        raise InputError('invalid integer: %r' % raw)
    return int(raw.strip())


def load(text: str):
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise InputError('invalid XML: %s' % exc) from exc
    for node in root.iter():
        node.tag = node.tag.split('}')[-1]
        for key in STRUCTURAL & node.attrib.keys():
            integer(node.attrib[key])
        if node.tag in ('validValue', 'choice') and node.text:
            if node.tag == 'choice':
                integer(node.text)
    types = {}
    for container in root:
        if container.tag == 'types':
            for child in container:
                if child.get('name'):
                    types[child.get('name')] = child
    def resolve(name, stack=()):
        if name in stack:
            raise InputError('cyclic reference: %s' % name)
        if name in PRIMITIVES and name not in types:
            return
        if name not in types:
            raise InputError('unknown type: %s' % name)
        node = types[name]
        for child in node.iter():
            for attr in ('type', 'encodingType'):
                if attr in child.attrib:
                    resolve(child.get(attr), stack + (name,))
    for node in root.iter():
        for attr in ('type', 'dimensionType', 'encodingType'):
            if attr in node.attrib:
                resolve(node.get(attr))
        if node.tag == 'ref':
            resolve(node.get('type', ''))
        if node.tag == 'type' and node.get('primitiveType') not in PRIMITIVES:
            raise InputError('unknown primitiveType: %s' % node.get('primitiveType'))
        if node.tag == 'group' and 'dimensionType' not in node.attrib:
            resolve('groupSizeEncoding')
    return root, types
