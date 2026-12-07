from __future__ import annotations

import json
import struct
import subprocess
import sys
import unittest
from pathlib import Path
from sbe_layout_check.decoder import check_schema_text, check_case_data, decode_composite, parse_case
from sbe_layout_check.models import InputError, PRIMITIVES
from sbe_layout_check.schema_loader import load

ROOT = Path(__file__).resolve().parent.parent
CLEAN = (ROOT / 'samples/clean.xml').read_text(encoding='utf-8')


def cli(*args):
    return subprocess.run([sys.executable, '-B', '-m', 'sbe_layout_check', *args], cwd=ROOT, capture_output=True, text=True)


def with_types(text):
    return CLEAN.replace('<types>', '<types>' + text)


class RequiredTests(unittest.TestCase):
    def test_null_defaults_per_type(self):
        self.assertEqual([PRIMITIVES[k][5] for k in ('int8','uint8','int16','uint16','int32','uint32','int64','uint64','char')], [-128,255,-32768,65535,-2**31,2**32-1,-2**63,2**64-1,0])

    def test_monthyear_null_65536_rejected(self):
        self.assertTrue(check_schema_text(with_types('<composite name="calendar"><type name="year" primitiveType="uint16" presence="optional" nullValue="65536"/></composite>')))

    def test_null_inside_range_rejected(self):
        self.assertTrue(check_schema_text(with_types('<type name="v" primitiveType="uint8" presence="optional" maxValue="255"/>')))

    def test_null_on_required_field_rejected(self):
        self.assertTrue(check_schema_text(CLEAN.replace('type="int32"', 'type="int32" nullValue="0"')))

    def test_offset_below_running_sum(self):
        xml = CLEAN.replace('</message>', '<field name="b" type="int8" offset="0"/></message>')
        self.assertIn('layout', [f.check_id for f in check_schema_text(xml)])
        xml = with_types('<type name="fixed" primitiveType="uint32" presence="constant">5</type>').replace('<field name="amount"', '<field name="fixedField" type="fixed" offset="20"/><field name="amount"')
        root, types = load(xml)
        from sbe_layout_check.layout import positions
        message = next(n for n in root if n.tag == 'message')
        self.assertEqual((0, 4), (positions(message, types)[0]['amount'], positions(message, types)[1]))
        self.assertEqual([], check_case_data(root, types, {'framing':'none', 'hex':'04000100010000002a000000', 'stated':{'fields':{'fixedField':5,'amount':42}}}))

    def test_block_length_below_field_sum(self):
        self.assertIn('layout', [f.check_id for f in check_schema_text(CLEAN.replace('id="1"><field', 'id="1" blockLength="1"><field'))])

    def test_field_after_group_and_group_after_data(self):
        extra = '<composite name="groupSizeEncoding"><type name="blockLength" primitiveType="uint16"/><type name="numInGroup" primitiveType="uint16"/></composite>'
        xml = with_types(extra).replace('<field name="amount"', '<group name="g"><field name="x" type="int8"/></group><field name="amount"')
        self.assertTrue(any('order' in str(f.expected) for f in check_schema_text(xml)))
        blob = '<composite name="blob"><type name="length" primitiveType="uint8"/><type name="varData" primitiveType="uint8" length="0"/></composite>'
        xml = with_types(extra + blob).replace('</message>', '<data name="d" type="blob"/><group name="g"><field name="x" type="int8"/></group></message>')
        self.assertTrue(any('order' in str(f.expected) for f in check_schema_text(xml)))

    def test_header_from_schema_8_vs_12_bytes(self):
        _, types = load(CLEAN)
        from sbe_layout_check.layout import size
        self.assertEqual(8, size(types['messageHeader'], types))
        _, types = load(CLEAN.replace('</composite>', '<type name="extra" primitiveType="uint32"/></composite>', 1))
        self.assertEqual(12, size(types['messageHeader'], types))
        xml = with_types('<type name="word" primitiveType="uint16"/>')
        for name in ('blockLength', 'templateId', 'schemaId', 'version'):
            xml = xml.replace('<type name="%s" primitiveType="uint16"/>' % name, '<ref name="%s" type="word"/>' % name)
        self.assertEqual([], check_schema_text(xml))
        root, types = load(xml)
        self.assertEqual([], check_case_data(root, types, {'framing':'none', 'hex':'04000100010000002a000000', 'stated':{'fields':{'amount':42}}}))

    def test_group_dimension_spec_example(self):
        xml = with_types('<composite name="dims"><type name="blockLength" primitiveType="uint16"/><type name="numInGroup" primitiveType="uint16"/><type name="numGroups" primitiveType="uint16"/><type name="numVarDataFields" primitiveType="uint16"/></composite>')
        _, types = load(xml)
        self.assertEqual({'blockLength':55,'numInGroup':3,'numGroups':1,'numVarDataFields':2}, decode_composite(types['dims'], types, bytes.fromhex('3700030001000200')))

    def test_big_endian_schema_decode(self):
        _, types = load(CLEAN)
        self.assertEqual(4, decode_composite(types['messageHeader'], types, bytes.fromhex('0004000100010000'), 'bigEndian')['blockLength'])
        xml = CLEAN.replace('<messageSchema ', '<messageSchema byteOrder="bigEndian" ').replace('</composite>', '<type name="extra" primitiveType="uint32"/></composite>', 1)
        xml = xml.replace('id="1"><field name="amount" id="1" type="int32"/>', 'id="2"><field name="quantity" type="uint16"/><field name="optional" type="int16" presence="optional"/><field name="real" type="float"/>').replace('id="1" version="0"', 'id="7" version="0"', 1)
        root, types = load(xml)
        case = {'framing':'sofh','hex':'0000001a5be000080002000700000000000001f480003fc00000','stated':{'header':{'headerLength':12},'fields':{'quantity':500,'optional':None,'real':1.5}}}
        self.assertEqual([], check_case_data(root, types, case))

    def test_sofh_length_and_encoding_type(self):
        root, types = load(CLEAN)
        out = check_case_data(root, types, {'framing':'sofh','hex':'00000011000004000100010000002a000000'})
        self.assertEqual(2, len([f for f in out if f.check_id == 'decode']))

    def test_newer_message_skips_unknown_root_bytes(self):
        extra = '<composite name="groupSizeEncoding"><type name="blockLength" primitiveType="uint16"/><type name="numInGroup" primitiveType="uint16"/></composite>'
        xml = with_types(extra).replace('version="0"', 'version="2"', 1).replace('</message>', '<field name="later" type="int32" offset="4" sinceVersion="2"/><group name="g"><field name="x" type="int16"/></group></message>').replace('type="int32"/></message>', 'type="int8"/></message>')
        root, types = load(xml)
        case = {'framing':'none','hex':'080001000100020007000000e7030000020001000c00','decoder_version':1,'stated':{'skipped_bytes':4,'groups':{'g':[{'fields':{'x':12}}]}}}
        self.assertEqual([], check_case_data(root, types, case))

    def test_older_message_field_absent_not_zero(self):
        xml = CLEAN.replace('version="0"', 'version="2"', 1).replace('</message>', '<field name="later" type="int32" sinceVersion="2"/></message>')
        root, types = load(xml)
        out = check_case_data(root, types, {'framing':'none','hex':'040001000100000007000000','stated':{'fields':{'later':0}}})
        self.assertIn('version-skip', [f.check_id for f in out])
        xml = with_types('<composite name="blob"><type name="length" primitiveType="uint8"/><type name="varData" primitiveType="uint8" length="0"/></composite>').replace('version="0"', 'version="2"', 1).replace('</message>', '<data name="d" type="blob" sinceVersion="2"/></message>')
        root, types = load(xml)
        case = {'framing':'none', 'hex':'04000100010000002a000000', 'stated':{'data':{'d':''}}}
        self.assertIn('version-skip', [f.check_id for f in check_case_data(root, types, case)])

    def test_var_data_overrun(self):
        xml = with_types('<composite name="blob"><type name="length" primitiveType="uint16"/><type name="varData" primitiveType="uint8" length="0"/></composite>').replace('<field name="amount" id="1" type="int32"/>', '<data name="payload" type="blob"/>')
        root, types = load(xml)
        out = check_case_data(root, types, {'framing':'none','hex':'000001000100000014004142'})
        self.assertIn('decode', [f.check_id for f in out])
        root, types = load(CLEAN)
        self.assertIn('decode', [f.check_id for f in check_case_data(root, types, {'framing':'none','hex':'04000100010000002a00'})])
        extra = '<composite name="groupSizeEncoding"><type name="blockLength" primitiveType="uint16"/><type name="numInGroup" primitiveType="uint16"/></composite>'
        xml = with_types(extra).replace('</message>', '<group name="g"><field name="x" type="int16"/></group></message>')
        root, types = load(xml)
        for suffix in ('0100', '0200010001'):
            self.assertIn('decode', [f.check_id for f in check_case_data(root, types, {'framing':'none','hex':'04000100010000002a000000' + suffix})])

    def test_bad_hex_exit_2(self):
        root, types = load(CLEAN)
        for value in ('1', 'xz', '0x12', 'aa bb'):
            with self.assertRaises(InputError): check_case_data(root, types, {'framing':'none','hex':value})
        for fixture in ('bad_hex_odd.json', 'bad_hex_nonhex.json', 'bad_hex_prefix.json', 'bad_hex_space.json'):
            result = cli('samples/clean.xml', 'tests/fixtures/' + fixture)
            self.assertEqual((2, ''), (result.returncode, result.stdout))

    def test_cli_clean_sample_exit_0(self):
        self.assertEqual(0, cli('samples/clean.xml', 'samples/clean.json').returncode)
        self.assertEqual(0, cli('samples/clean.xml').returncode)

    def test_cli_bad_sample_exit_1(self):
        result = cli('samples/bad.xml', 'samples/bad.json')
        self.assertEqual(1, result.returncode)
        for check in ('schema-rules', 'layout', 'decode', 'version-skip'): self.assertIn(check + ' error:', result.stdout)

    def test_missing_schema_arg_exit_2(self):
        self.assertEqual(2, cli().returncode)
        self.assertEqual(2, cli('--unknown').returncode)

    def test_malformed_xml_json_unknown_type_and_short_header_exit_2(self):
        for schema, case in [('tests/fixtures/malformed.xml', None), ('tests/fixtures/unknown.xml', None), ('samples/clean.xml','tests/fixtures/malformed.json'), ('samples/clean.xml','tests/fixtures/short.json'), ('samples/clean.xml','tests/fixtures/bad_hex.json')]:
            self.assertEqual(2, cli(*([schema, case] if case else [schema])).returncode)
        with self.assertRaises(InputError): parse_case('{"x":NaN}')
        with self.assertRaises(InputError): load(with_types('<composite name="a"><ref name="b" type="a"/></composite>'))

    def test_since_version_empty_group_header_and_vardata_schema_rules(self):
        xml = with_types('<composite name="groupSizeEncoding"><type name="blockLength" primitiveType="int16"/></composite><composite name="blob"><type name="length" primitiveType="int16" presence="optional"/><type name="varData" primitiveType="uint8" length="0"/></composite>').replace('</message>', '<group name="g" sinceVersion="1"/><data name="v" type="blob"/></message>')
        self.assertGreaterEqual(len(check_schema_text(xml)), 4)
        self.assertEqual([], check_schema_text(with_types('<type name="full" primitiveType="uint8" minValue="0" maxValue="255"/>')))
        for bad in (CLEAN.replace('name="version" primitiveType="uint16"', 'name="wrong" primitiveType="uint16"'), CLEAN.replace('name="version" primitiveType="uint16"', 'name="version" primitiveType="int16"')):
            self.assertTrue(any('header' in str(f.expected).lower() for f in check_schema_text(bad)))

    def test_json_output_and_float_enum_set_decode(self):
        result = cli('--json', 'samples/clean.xml')
        self.assertTrue(json.loads(result.stdout)['ok'])
        result = cli('--json', 'samples/bad.xml')
        self.assertFalse(json.loads(result.stdout)['ok'])
        root, types = load(CLEAN)
        with self.assertRaises(InputError): check_case_data(root, types, {'framing':'none','hex':'','stated':{'header':[]}})
        out = check_case_data(root, types, {'framing':'none','hex':'04000100010000002a000000','stated':{'offsets':{'amount':1}}})
        self.assertIn('layout', [f.check_id for f in out])
        extra = '<enum name="shade" encodingType="uint8"><validValue name="light">1</validValue></enum><set name="flags" encodingType="uint8"><choice name="first">0</choice><choice name="third">2</choice></set><type name="real" primitiveType="float"/>'
        xml = with_types(extra).replace('<field name="amount" id="1" type="int32"/>', '<field name="colour" type="shade"/><field name="bits" type="flags"/><field name="value" type="real"/>')
        root, types = load(xml)
        case = {'framing':'none','hex':'060001000100000001050000c03f','stated':{'fields':{'colour':'light','bits':['first','third'],'value':1.5}}}
        self.assertEqual([], check_case_data(root, types, case))
        case['stated']['fields']['value'] = 1e100
        self.assertTrue(check_case_data(root, types, case))

        # Nested floating-point values preserve their wire representation.
        extra = ('<type name="pair" primitiveType="float" length="2"/>'
                 '<composite name="measure"><type name="signed" primitiveType="double"/>'
                 '<ref name="values" type="pair"/></composite>'
                 '<type name="optionalReal" primitiveType="float" presence="optional"/>'
                 '<type name="letters" primitiveType="char" length="3"/>')
        xml = with_types(extra).replace('<field name="amount" id="1" type="int32"/>',
            '<field name="m" type="measure"/><field name="empty" type="optionalReal"/><field name="letter" type="char"/><field name="word" type="letters"/>')
        root, types = load(xml)
        body = struct.pack('<dfff', -0.0, -0.0, 1.5, float('nan')) + b'QAB\0'
        case = {'framing':'none', 'hex':(struct.pack('<HHHH', len(body), 1, 1, 0) + body).hex(),
                'stated':{'fields':{'m':{'signed':-0.0, 'values':[-0.0,1.5]}, 'empty':None, 'letter':'Q', 'word':'AB'}}}
        self.assertEqual([], check_case_data(root, types, case))
        case['stated']['fields']['m']['signed'] = 0.0
        self.assertIn('decode', [f.check_id for f in check_case_data(root, types, case)])
        case['stated']['fields']['m']['signed'] = -0.0
        case['stated']['fields']['m']['values'][0] = 0.0
        self.assertIn('decode', [f.check_id for f in check_case_data(root, types, case)])
        for invalid in ('1', True, {'signed':'bad', 'values':[0.0, 1.5]}, {'signed':0.0, 'values':[False, 1.5]}):
            case['stated']['fields']['m'] = invalid
            with self.assertRaises(InputError): check_case_data(root, types, case)
        root, types = load(CLEAN)
        for invalid in ('42', True, [], {}):
            with self.assertRaises(InputError):
                check_case_data(root, types, {'framing':'none','hex':'04000100010000002a000000','stated':{'fields':{'amount':invalid}}})
        # Optional char-backed enum decodes wire 0x00 as None without error.
        char_enum = '<enum name="side" encodingType="char"><validValue name="buy">B</validValue></enum>'
        xml = with_types(char_enum).replace('<field name="amount" id="1" type="int32"/>', '<field name="side" type="side" presence="optional"/>')
        root, types = load(xml)
        self.assertEqual([], check_case_data(root, types, {'framing':'none','hex':'010001000100000000','stated':{'fields':{'side':None}}}))
        # Inherited bounds on ref-backed numInGroup and var-data length are enforced.
        bounded = ('<type name="smallCount" primitiveType="uint16" maxValue="1"/>'
                   '<composite name="groupSizeEncoding"><type name="blockLength" primitiveType="uint16"/><ref name="numInGroup" type="smallCount"/></composite>'
                   '<type name="smallLen" primitiveType="uint8" maxValue="2"/>'
                   '<composite name="blob"><ref name="length" type="smallLen"/><type name="varData" primitiveType="uint8" length="0"/></composite>')
        xml = with_types(bounded).replace('</message>', '<group name="g"><field name="x" type="uint8"/></group><data name="d" type="blob"/></message>')
        root, types = load(xml)
        payload = struct.pack('<HHHHIHHBBBBB', 4, 1, 1, 0, 0, 1, 2, 9, 8, 3, 65, 66) + b'C'
        findings = check_case_data(root, types, {'framing':'none','hex':payload.hex()})
        self.assertEqual(2, len([f for f in findings if f.check_id == 'decode' and 'maxValue' in str(f.expected)]))
        # Unknown stated field/group/data names raise InputError.
        root, types = load(CLEAN)
        for bad_stated in ({'fields': {'typo': 999}}, {'groups': {'missing': []}}, {'group_dimensions': {'missing': {}}}, {'data': {'missing': ''}}):
            with self.assertRaises(InputError):
                check_case_data(root, types, {'framing':'none','hex':'04000100010000002a000000','stated':bad_stated})
        # Trailing bytes after a same-version message (raw or SOFH) produce a decode finding.
        self.assertIn('decode', [f.check_id for f in check_case_data(root, types, {'framing':'none','hex':'04000100010000002a000000ff'})])
        self.assertIn('decode', [f.check_id for f in check_case_data(root, types, {'framing':'sofh','hex':'00000013eb5004000100010000002a000000ff'})])
        # Null sentinel in optional var-data length reports a decode finding instead of crashing.
        opt_blob = '<composite name="blob"><type name="length" primitiveType="uint8" presence="optional"/><type name="varData" primitiveType="uint8" length="0"/></composite>'
        root, types = load(with_types(opt_blob).replace('</message>', '<data name="d" type="blob"/></message>'))
        null_len_findings = check_case_data(root, types, {'framing':'none','hex':'04000100010000002a000000ff'})
        self.assertIn('decode', [f.check_id for f in null_len_findings])
        # Enum validValue outside primitive wire range produces a schema-rules finding.
        for bad_val in ('256', '-1'):
            enum_xml = with_types(f'<enum name="bad" encodingType="uint8"><validValue name="x">{bad_val}</validValue></enum>')
            self.assertIn('schema-rules', [f.check_id for f in check_schema_text(enum_xml)])
        # Zero-width group entries with huge numInGroup fail promptly instead of looping.
        big_group = ('<composite name="groupSizeEncoding"><type name="blockLength" primitiveType="uint16"/><type name="numInGroup" primitiveType="uint32"/></composite>')
        root, types = load(with_types(big_group).replace('</message>', '<group name="g"><field name="x" type="uint16"/></group></message>'))
        payload = struct.pack('<HHHHIHI', 4, 1, 1, 0, 42, 0, 1000000000)
        self.assertIn('decode', [f.check_id for f in check_case_data(root, types, {'framing':'none','hex':payload.hex()})])
        # Decoded fields are checked against declared minValue/maxValue.
        bounded_field = CLEAN.replace('type="int32"/>', 'type="int32" maxValue="10"/>')
        root, types = load(bounded_field)
        self.assertIn('decode', [f.check_id for f in check_case_data(root, types, {'framing':'none','hex':'04000100010000002a000000','stated':{'fields':{'amount':42}}})])
        # Multi-element messageHeader members are rejected by schema rules and do not crash decode.
        bad_hdr = CLEAN.replace('name="blockLength" primitiveType="uint16"', 'name="blockLength" primitiveType="uint16" length="2"')
        self.assertTrue(any('header' in str(f.expected).lower() for f in check_schema_text(bad_hdr)))
        root, types = load(bad_hdr)
        self.assertEqual([], check_case_data(root, types, {'framing':'none','hex':'040000000100010000002a000000'}))


def run_main(files, *args):
    # Run the CLI in-process on in-memory files, so the test writes nothing.
    import io
    from contextlib import redirect_stderr, redirect_stdout
    from unittest.mock import patch
    from sbe_layout_check.cli import main
    out, err = io.StringIO(), io.StringIO()
    with patch('builtins.open', lambda path, *a, **k: io.StringIO(files[path])), redirect_stdout(out), redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


class FollowUpTests(unittest.TestCase):
    def test_constant_message_header_members_rejected_without_crash(self):
        for name, value in (('blockLength', '4'), ('templateId', '1'), ('schemaId', '1'), ('version', '0')):
            with self.subTest(name=name):
                xml = CLEAN.replace('<type name="%s" primitiveType="uint16"/>' % name,
                                    '<type name="%s" primitiveType="uint16" presence="constant">%s</type>' % (name, value))
                rules = check_schema_text(xml)
                self.assertIn('non-constant header member ' + name, [f.expected for f in rules])
                root, types = load(xml)
                self.assertEqual([], check_case_data(root, types, {'framing': 'none', 'hex': '010001000000' + '2a000000'}))
        # A constant reached through a ref is still a constant.
        xml = with_types('<type name="fixedLen" primitiveType="uint16" presence="constant">4</type>').replace(
            '<type name="blockLength" primitiveType="uint16"/>', '<ref name="blockLength" type="fixedLen"/>')
        self.assertIn('non-constant header member blockLength', [f.expected for f in check_schema_text(xml)])
        # Extra constant header members (not read by the decoder) stay allowed.
        xml = CLEAN.replace('</composite>', '<type name="tag" primitiveType="uint8" presence="constant">7</type></composite>', 1)
        self.assertEqual([], check_schema_text(xml))
        root, types = load(xml)
        self.assertEqual([], check_case_data(root, types, {'framing': 'none', 'hex': '04000100010000002a000000', 'stated': {'fields': {'amount': 42}}}))

    def test_constant_header_member_cli_reports_finding_not_traceback(self):
        xml = CLEAN.replace('<type name="blockLength" primitiveType="uint16"/>', '<type name="blockLength" primitiveType="uint16" presence="constant">4</type>')
        code, out, err = run_main({'s.xml': xml, 'c.json': '{"framing": "none", "hex": "0100010000002a000000"}'}, 's.xml', 'c.json')
        self.assertEqual((1, ''), (code, err))
        self.assertIn("schema-rules error: expected 'non-constant header member blockLength'", out)

    def test_enum_and_set_values_after_active_version_are_not_decoded(self):
        extra = ('<enum name="shade" encodingType="uint8"><validValue name="light">1</validValue>'
                 '<validValue name="dark" sinceVersion="2">2</validValue></enum>'
                 '<set name="flags" encodingType="uint8"><choice name="first">0</choice>'
                 '<choice name="later" sinceVersion="2">1</choice></set>')
        xml = with_types(extra).replace('version="0"', 'version="2"', 1).replace(
            '<field name="amount" id="1" type="int32"/>', '<field name="colour" type="shade"/><field name="bits" type="flags"/>')
        self.assertEqual([], check_schema_text(xml))
        root, types = load(xml)

        def case(version, colour, bits, stated, decoder_version=None):
            out = {'framing': 'none', 'hex': struct.pack('<HHHHBB', 2, 1, 1, version, colour, bits).hex(), 'stated': {'fields': stated}}
            if decoder_version is not None:
                out['decoder_version'] = decoder_version
            return check_case_data(root, types, out)

        # Version-2 messages know both values.
        self.assertEqual([], case(2, 2, 3, {'colour': 'dark', 'bits': ['first', 'later']}))
        # A version-0 message cannot carry values added in version 2.
        out = case(0, 2, 1, {})
        self.assertEqual([('version-skip', 'enum value known at version 0', 2)], [(f.check_id, f.expected, f.stated) for f in out])
        out = case(0, 2, 1, {'colour': 'dark'})
        self.assertIn('version-skip', [f.check_id for f in out])
        self.assertIn(('decode', None, 'dark'), [(f.check_id, f.expected, f.stated) for f in out])
        out = case(0, 1, 3, {'colour': 'light', 'bits': ['first']})
        self.assertEqual([('version-skip', 'set choice known at version 0', 'later')], [(f.check_id, f.expected, f.stated) for f in out])
        # Older values still decode in older messages.
        self.assertEqual([], case(0, 1, 1, {'colour': 'light', 'bits': ['first']}))
        # A version-1 decoder reading a version-2 message does not know the new values either.
        out = case(2, 2, 1, {}, decoder_version=1)
        self.assertEqual([('version-skip', 'enum value known at version 1', 2)], [(f.check_id, f.expected, f.stated) for f in out])

    def test_malformed_group_and_data_bounds_report_findings_without_raising(self):
        for attr in ('minValue', 'maxValue'):
            with self.subTest(attr=attr):
                dims = ('<composite name="groupSizeEncoding"><type name="blockLength" primitiveType="uint16"/>'
                        '<type name="numInGroup" primitiveType="uint16" %s="wat"/></composite>' % attr)
                xml = with_types(dims).replace('</message>', '<group name="g"><field name="x" type="uint8"/></group></message>')
                self.assertIn('valid ' + attr, [f.expected for f in check_schema_text(xml)])
                root, types = load(xml)
                payload = struct.pack('<HHHHiHHB', 4, 1, 1, 0, 42, 1, 1, 7)
                self.assertEqual([], check_case_data(root, types, {'framing': 'none', 'hex': payload.hex(), 'stated': {'groups': {'g': [{'fields': {'x': 7}}]}}}))
                blob = ('<composite name="blob"><type name="length" primitiveType="uint8" %s="x"/>'
                        '<type name="varData" primitiveType="uint8" length="0"/></composite>' % attr)
                xml = with_types(blob).replace('</message>', '<data name="d" type="blob"/></message>')
                self.assertIn('valid ' + attr, [f.expected for f in check_schema_text(xml)])
                root, types = load(xml)
                payload = struct.pack('<HHHHiB', 4, 1, 1, 0, 42, 1) + b'A'
                self.assertEqual([], check_case_data(root, types, {'framing': 'none', 'hex': payload.hex(), 'stated': {'data': {'d': '41'}}}))
        # The CLI prints the schema finding instead of a traceback.
        dims = ('<composite name="groupSizeEncoding"><type name="blockLength" primitiveType="uint16"/>'
                '<type name="numInGroup" primitiveType="uint16" maxValue="wat"/></composite>')
        xml = with_types(dims).replace('</message>', '<group name="g"><field name="x" type="uint8"/></group></message>')
        case = json.dumps({'framing': 'none', 'hex': struct.pack('<HHHHiHHB', 4, 1, 1, 0, 42, 1, 1, 7).hex()})
        code, out, err = run_main({'s.xml': xml, 'c.json': case}, 's.xml', 'c.json')
        self.assertEqual((1, ''), (code, err))
        self.assertIn("schema-rules error: expected 'valid maxValue'; stated 'wat'", out)
        # Well-formed bounds are still enforced.
        dims = dims.replace('maxValue="wat"', 'maxValue="0"')
        xml = with_types(dims).replace('</message>', '<group name="g"><field name="x" type="uint8"/></group></message>')
        root, types = load(xml)
        out = check_case_data(root, types, {'framing': 'none', 'hex': struct.pack('<HHHHiHHB', 4, 1, 1, 0, 42, 1, 1, 7).hex()})
        self.assertIn(('decode', 'maxValue 0', 1), [(f.check_id, f.expected, f.stated) for f in out])

    def test_constant_enum_decodes_without_wire_bytes(self):
        shade_v0 = '<enum name="shade" encodingType="uint8"><validValue name="light">1</validValue></enum>'
        shade_v2 = ('<enum name="shade" encodingType="uint8">'
                    '<validValue name="light">1</validValue>'
                    '<validValue name="dark" sinceVersion="2">2</validValue>'
                    '</enum>')
        # Constant enum as the sole field in a zero-length root block.
        xml = with_types(shade_v0).replace('<field name="amount" id="1" type="int32"/>',
                                           '<field name="colour" id="1" type="shade" presence="constant" valueRef="shade.light"/>')
        self.assertEqual([], check_schema_text(xml))
        root, types = load(xml)
        hdr = struct.pack('<HHHH', 0, 1, 1, 0).hex()
        self.assertEqual([], check_case_data(root, types, {'framing': 'none', 'hex': hdr, 'stated': {'fields': {'colour': 'light'}}}))
        # Constant enum followed by a wire field does not consume the following field's bytes.
        xml2 = with_types(shade_v0).replace('<field name="amount" id="1" type="int32"/>',
                                            '<field name="colour" id="1" type="shade" presence="constant" valueRef="shade.light"/>'
                                            '<field name="amount" id="2" type="int32"/>')
        self.assertEqual([], check_schema_text(xml2))
        root2, types2 = load(xml2)
        payload = struct.pack('<HHHHi', 4, 1, 1, 0, 42).hex()
        self.assertEqual([], check_case_data(root2, types2, {'framing': 'none', 'hex': payload, 'stated': {'fields': {'colour': 'light', 'amount': 42}}}))
        # Constant enum referencing a value newer than active version reports version-skip.
        xml3 = with_types(shade_v2).replace('version="0"', 'version="2"', 1).replace(
            '<field name="amount" id="1" type="int32"/>',
            '<field name="colour" id="1" type="shade" presence="constant" valueRef="shade.dark"/>')
        self.assertEqual([], check_schema_text(xml3))
        root3, types3 = load(xml3)
        out = check_case_data(root3, types3, {'framing': 'none', 'hex': struct.pack('<HHHH', 0, 1, 1, 0).hex()})
        self.assertEqual([('version-skip', 'enum value known at version 0', 'dark')], [(f.check_id, f.expected, f.stated) for f in out])
        # Invalid valueRef reports decode finding without crashing.
        xml4 = with_types(shade_v0).replace('<field name="amount" id="1" type="int32"/>',
                                            '<field name="colour" id="1" type="shade" presence="constant" valueRef="other.light"/>')
        root4, types4 = load(xml4)
        out4 = check_case_data(root4, types4, {'framing': 'none', 'hex': hdr})
        self.assertEqual([('decode', 'valid constant enum valueRef', 'other.light')], [(f.check_id, f.expected, f.stated) for f in out4])

    def test_newer_wire_sections_consumed_before_known_sections(self):
        extra = ('<composite name="groupSizeEncoding"><type name="blockLength" primitiveType="uint16"/>'
                 '<type name="numInGroup" primitiveType="uint16"/></composite>'
                 '<composite name="blob"><type name="length" primitiveType="uint8"/>'
                 '<type name="varData" primitiveType="uint8" length="0"/></composite>')
        xml = with_types(extra).replace('version="0"', 'version="2"', 1).replace(
            '</message>',
            '<group name="g" sinceVersion="2"><field name="x" type="uint8"/></group>'
            '<data name="d" type="blob"/></message>')
        self.assertEqual([], check_schema_text(xml))
        root, types = load(xml)
        # Wire version 2 contains group g (blockLength=1, numInGroup=1, entry=0x99) then data d (len=1, 0x41).
        msg_v2 = struct.pack('<HHHHiHHBBB', 4, 1, 1, 2, 42, 1, 1, 0x99, 1, 0x41).hex()
        self.assertEqual([], check_case_data(root, types, {'framing': 'none', 'hex': msg_v2, 'decoder_version': 1, 'stated': {'data': {'d': '41'}}}))
        # Providing wrong data fails decode (proves 0x41 was decoded, not group dimension byte 0x00).
        bad = check_case_data(root, types, {'framing': 'none', 'hex': msg_v2, 'decoder_version': 1, 'stated': {'data': {'d': '00'}}})
        self.assertEqual([('decode', '41', '00')], [(f.check_id, f.expected, f.stated) for f in bad])
        # Stating the skipped group still reports version-skip while decoding d cleanly.
        both = check_case_data(root, types, {'framing': 'none', 'hex': msg_v2, 'decoder_version': 1,
                                             'stated': {'groups': {'g': [{'fields': {'x': 0x99}}]}, 'data': {'d': '41'}}})
        self.assertEqual(['version-skip'], [f.check_id for f in both])
        # Older wire version 0 omits group g completely so data d immediately follows root block.
        msg_v0 = struct.pack('<HHHHiBB', 4, 1, 1, 0, 42, 1, 0x41).hex()
        self.assertEqual([], check_case_data(root, types, {'framing': 'none', 'hex': msg_v0, 'decoder_version': 2, 'stated': {'data': {'d': '41'}}}))
        # A newer data section preceding an older data section is also consumed on the wire.
        xml_data = with_types(extra).replace('version="0"', 'version="2"', 1).replace(
            '</message>',
            '<data name="newer" type="blob" sinceVersion="2"/><data name="older" type="blob"/></message>')
        root_d, types_d = load(xml_data)
        msg_d = struct.pack('<HHHHiBBBB', 4, 1, 1, 2, 42, 1, 0xaa, 1, 0x41).hex()
        self.assertEqual([], check_case_data(root_d, types_d, {'framing': 'none', 'hex': msg_d, 'decoder_version': 1, 'stated': {'data': {'older': '41'}}}))

    def test_var_data_honors_composite_offsets(self):
        # One-byte length at offset 0 and varData at offset 2 -> 01 00 41 decodes payload 41 with no trailing bytes.
        padded = ('<composite name="blob">'
                  '<type name="length" primitiveType="uint8"/>'
                  '<type name="varData" primitiveType="uint8" length="0" offset="2"/>'
                  '</composite>')
        xml = with_types(padded).replace('</message>', '<data name="d" type="blob"/></message>')
        self.assertEqual([], check_schema_text(xml))
        root, types = load(xml)
        payload = struct.pack('<HHHHiBBB', 4, 1, 1, 0, 42, 1, 0, 0x41).hex()
        self.assertEqual([], check_case_data(root, types, {'framing': 'none', 'hex': payload, 'stated': {'data': {'d': '41'}}}))
        # Zero-length payload still requires composite width (2 bytes); 1 byte is truncated.
        empty_ok = struct.pack('<HHHHiBB', 4, 1, 1, 0, 42, 0, 0).hex()
        self.assertEqual([], check_case_data(root, types, {'framing': 'none', 'hex': empty_ok, 'stated': {'data': {'d': ''}}}))
        empty_short = struct.pack('<HHHHiB', 4, 1, 1, 0, 42, 0).hex()
        self.assertIn('decode', [f.check_id for f in check_case_data(root, types, {'framing': 'none', 'hex': empty_short})])
        # Non-zero offset on length as well as varData.
        padded2 = ('<composite name="blob">'
                   '<type name="length" primitiveType="uint8" offset="1"/>'
                   '<type name="varData" primitiveType="uint8" length="0" offset="4"/>'
                   '</composite>')
        xml2 = with_types(padded2).replace('</message>', '<data name="d" type="blob"/></message>')
        self.assertEqual([], check_schema_text(xml2))
        root2, types2 = load(xml2)
        payload2 = struct.pack('<HHHHiBBBBB', 4, 1, 1, 0, 42, 0, 1, 0, 0, 0x41).hex()
        self.assertEqual([], check_case_data(root2, types2, {'framing': 'none', 'hex': payload2, 'stated': {'data': {'d': '41'}}}))

    def test_declared_padding_enforced_for_same_version_blocks(self):
        # Message with blockLength="8" (4 bytes field + 4 bytes declared padding).
        xml = CLEAN.replace('id="1"><field', 'id="1" blockLength="8"><field')
        self.assertEqual([], check_schema_text(xml))
        root, types = load(xml)
        truncated = struct.pack('<HHHHi', 4, 1, 1, 0, 42).hex()
        out = check_case_data(root, types, {'framing': 'none', 'hex': truncated, 'stated': {'fields': {'amount': 42}}})
        self.assertEqual([('decode', 'blockLength >= 8', 4)], [(f.check_id, f.expected, f.stated) for f in out])
        padded = struct.pack('<HHHHiI', 8, 1, 1, 0, 42, 0).hex()
        self.assertEqual([], check_case_data(root, types, {'framing': 'none', 'hex': padded, 'stated': {'fields': {'amount': 42}}}))
        # Older wire version (v0) is not forced to satisfy v2 declared blockLength.
        xml_v2 = CLEAN.replace('version="0"', 'version="2"', 1).replace('id="1"><field', 'id="1" blockLength="12"><field').replace(
            '</message>', '<field name="later" id="2" type="int32" sinceVersion="2"/></message>')
        self.assertEqual([], check_schema_text(xml_v2))
        root_v2, types_v2 = load(xml_v2)
        self.assertEqual([], check_case_data(root_v2, types_v2, {'framing': 'none', 'hex': truncated, 'stated': {'fields': {'amount': 42}}}))
        # Current-version wire enforces root declared blockLength even with an older decoder_version.
        v2_short = struct.pack('<HHHHi', 4, 1, 1, 2, 42).hex()
        self.assertEqual([('decode', 'blockLength >= 12', 4)], [(f.check_id, f.expected, f.stated) for f in check_case_data(root_v2, types_v2, {'framing': 'none', 'hex': v2_short, 'decoder_version': 1})])
        v2_unpadded = struct.pack('<HHHHii', 8, 1, 1, 2, 42, 99).hex()
        self.assertEqual([('decode', 'blockLength >= 12', 8)], [(f.check_id, f.expected, f.stated) for f in check_case_data(root_v2, types_v2, {'framing': 'none', 'hex': v2_unpadded, 'decoder_version': 1})])
        v2_padded = struct.pack('<HHHHiiI', 12, 1, 1, 2, 42, 99, 0).hex()
        self.assertEqual([], check_case_data(root_v2, types_v2, {'framing': 'none', 'hex': v2_padded, 'decoder_version': 1, 'stated': {'fields': {'amount': 42}, 'skipped_bytes': 8}}))
        # Group with declared blockLength="8" padding enforces entry_size >= 8 at schema version.
        dims = '<composite name="groupSizeEncoding"><type name="blockLength" primitiveType="uint16"/><type name="numInGroup" primitiveType="uint16"/></composite>'
        g_xml = with_types(dims).replace('</message>', '<group name="g" blockLength="8"><field name="x" type="int32"/></group></message>')
        self.assertEqual([], check_schema_text(g_xml))
        g_root, g_types = load(g_xml)
        g_short = struct.pack('<HHHHiHHi', 4, 1, 1, 0, 42, 4, 1, 9).hex()
        self.assertIn(('decode', 'group blockLength >= 8', 4), [(f.check_id, f.expected, f.stated) for f in check_case_data(g_root, g_types, {'framing': 'none', 'hex': g_short})])
        g_ok = struct.pack('<HHHHiHHiI', 4, 1, 1, 0, 42, 8, 1, 9, 0).hex()
        self.assertEqual([], check_case_data(g_root, g_types, {'framing': 'none', 'hex': g_ok, 'stated': {'groups': {'g': [{'fields': {'x': 9}}]}}}))
        # Current-version wire enforces group declared blockLength even when decoder_version is older.
        g_v2_xml = with_types(dims).replace('version="0"', 'version="2"', 1).replace(
            '</message>', '<group name="g" blockLength="8"><field name="x" type="int32"/></group></message>')
        self.assertEqual([], check_schema_text(g_v2_xml))
        gv2_root, gv2_types = load(g_v2_xml)
        gv2_short = struct.pack('<HHHHiHHi', 4, 1, 1, 2, 42, 4, 1, 9).hex()
        self.assertIn(('decode', 'group blockLength >= 8', 4), [(f.check_id, f.expected, f.stated) for f in check_case_data(gv2_root, gv2_types, {'framing': 'none', 'hex': gv2_short, 'decoder_version': 1})])
        gv2_ok = struct.pack('<HHHHiHHiI', 4, 1, 1, 2, 42, 8, 1, 9, 0).hex()
        self.assertEqual([], check_case_data(gv2_root, gv2_types, {'framing': 'none', 'hex': gv2_ok, 'decoder_version': 1, 'stated': {'groups': {'g': [{'fields': {'x': 9}}]}}}))
        # Skipped newer group on current-version wire also enforces declared blockLength.
        g_newer_xml = with_types(dims).replace('version="0"', 'version="2"', 1).replace(
            '</message>', '<group name="g" sinceVersion="2" blockLength="8"><field name="x" type="int32"/></group></message>')
        self.assertEqual([], check_schema_text(g_newer_xml))
        gn_root, gn_types = load(g_newer_xml)
        self.assertIn(('decode', 'group blockLength >= 8', 4), [(f.check_id, f.expected, f.stated) for f in check_case_data(gn_root, gn_types, {'framing': 'none', 'hex': gv2_short, 'decoder_version': 1})])
        self.assertEqual([], check_case_data(gn_root, gn_types, {'framing': 'none', 'hex': gv2_ok, 'decoder_version': 1}))

    def test_constant_only_zero_width_group_entries(self):
        extra = ('<type name="fixedTag" primitiveType="uint8" presence="constant">7</type>'
                 '<composite name="groupSizeEncoding"><type name="blockLength" primitiveType="uint16"/>'
                 '<type name="numInGroup" primitiveType="uint32"/></composite>'
                 '<composite name="blob"><type name="length" primitiveType="uint8"/>'
                 '<type name="varData" primitiveType="uint8" length="0"/></composite>')
        xml = with_types(extra).replace('</message>', '<group name="g"><field name="tag" type="fixedTag"/></group><data name="d" type="blob"/></message>')
        self.assertEqual([], check_schema_text(xml))
        root, types = load(xml)
        # Single zero-width constant-only entry followed by var-data decodes cleanly.
        payload = struct.pack('<HHHHiHIBB', 4, 1, 1, 0, 42, 0, 1, 1, 0x41).hex()
        self.assertEqual([], check_case_data(root, types, {'framing': 'none', 'hex': payload,
                                                           'stated': {'groups': {'g': [{'fields': {'tag': 7}}]}, 'data': {'d': '41'}}}))
        # Mismatched stated constant value on a later entry is detected.
        payload2 = struct.pack('<HHHHiHIBB', 4, 1, 1, 0, 42, 0, 2, 1, 0x41).hex()
        bad = check_case_data(root, types, {'framing': 'none', 'hex': payload2,
                                            'stated': {'groups': {'g': [{'fields': {'tag': 7}}, {'fields': {'tag': 9}}]}, 'data': {'d': '41'}}})
        self.assertEqual([('decode', 7, 9)], [(f.check_id, f.expected, f.stated) for f in bad])
        # Huge numInGroup completes promptly without looping count times.
        huge = struct.pack('<HHHHiHIBB', 4, 1, 1, 0, 42, 0, 1000000000, 1, 0x41).hex()
        self.assertEqual([], check_case_data(root, types, {'framing': 'none', 'hex': huge, 'stated': {'data': {'d': '41'}}}))
        # Constant-only group with declared non-zero blockLength still rejects entry_size=0.
        padded_xml = with_types(extra).replace('</message>', '<group name="g" blockLength="4"><field name="tag" type="fixedTag"/></group></message>')
        self.assertEqual([], check_schema_text(padded_xml))
        p_root, p_types = load(padded_xml)
        p_short = struct.pack('<HHHHiHI', 4, 1, 1, 0, 42, 0, 1).hex()
        self.assertIn(('decode', 'group blockLength >= 4', 0), [(f.check_id, f.expected, f.stated) for f in check_case_data(p_root, p_types, {'framing': 'none', 'hex': p_short})])
        # Skipped newer constant-only group with huge count completes promptly and leaves following data intact.
        v2_xml = with_types(extra).replace('version="0"', 'version="2"', 1).replace(
            '</message>', '<group name="g" sinceVersion="2"><field name="tag" type="fixedTag"/></group><data name="d" type="blob"/></message>')
        self.assertEqual([], check_schema_text(v2_xml))
        v2_root, v2_types = load(v2_xml)
        v2_huge = struct.pack('<HHHHiHIBB', 4, 1, 1, 2, 42, 0, 1000000000, 1, 0x41).hex()
        self.assertEqual([], check_case_data(v2_root, v2_types, {'framing': 'none', 'hex': v2_huge, 'decoder_version': 1, 'stated': {'data': {'d': '41'}}}))
        # Zero-width composite fields whose members are all constants also count as constant-only.
        comp_extra = (extra
                      + '<composite name="innerConst"><type name="code" primitiveType="uint8" presence="constant">3</type></composite>'
                      + '<composite name="outerConst"><ref name="tag" type="fixedTag"/><ref name="inner" type="innerConst"/>'
                      + '<composite name="inline"><type name="ver" primitiveType="uint8" presence="constant">5</type></composite></composite>'
                      + '<composite name="emptyComp"/>')
        comp_xml = with_types(comp_extra).replace('</message>', '<group name="g"><field name="meta" type="outerConst"/></group><data name="d" type="blob"/></message>')
        self.assertEqual([], check_schema_text(comp_xml))
        c_root, c_types = load(comp_xml)
        expected_meta = {'tag': 7, 'inner': {'code': 3}, 'inline': {'ver': 5}}
        self.assertEqual([], check_case_data(c_root, c_types, {'framing': 'none', 'hex': payload,
                                                               'stated': {'groups': {'g': [{'fields': {'meta': expected_meta}}]}, 'data': {'d': '41'}}}))
        bad_meta = check_case_data(c_root, c_types, {'framing': 'none', 'hex': payload2,
                                                     'stated': {'groups': {'g': [{'fields': {'meta': expected_meta}},
                                                                                 {'fields': {'meta': {'tag': 7, 'inner': {'code': 9}, 'inline': {'ver': 5}}}}]},
                                                                'data': {'d': '41'}}})
        self.assertEqual([('decode', expected_meta, {'tag': 7, 'inner': {'code': 9}, 'inline': {'ver': 5}})],
                         [(f.check_id, f.expected, f.stated) for f in bad_meta])
        self.assertEqual([], check_case_data(c_root, c_types, {'framing': 'none', 'hex': huge, 'stated': {'data': {'d': '41'}}}))
        # An empty composite is not constant-only and rejects zero-width entries.
        empty_xml = with_types(comp_extra).replace('</message>', '<group name="g"><field name="empty" type="emptyComp"/></group></message>')
        self.assertEqual([], check_schema_text(empty_xml))
        e_root, e_types = load(empty_xml)
        e_zero = struct.pack('<HHHHiHI', 4, 1, 1, 0, 42, 0, 1).hex()
        self.assertIn(('decode', 'non-zero group entry size', 0), [(f.check_id, f.expected, f.stated) for f in check_case_data(e_root, e_types, {'framing': 'none', 'hex': e_zero})])
