#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2026 The P4 Language Consortium & Devansh Singh
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for check_spec_protos.py. Run with: python3 tools/test_check_spec_protos.py"""

import io
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout

import check_spec_protos


PROTO_HEADER = 'syntax = "proto3";\npackage p4.v1;\n'


def block(*lines):
    return '[source,protobuf]\n----\n' + '\n'.join(lines) + '\n----\n'


def run_check(spec_body, protos):
    """Lints spec_body against a throwaway proto directory built from protos
    (a dict of file name -> file content) and returns (stdout, error count)."""
    with tempfile.TemporaryDirectory() as tmp:
        proto_dir = Path(tmp) / 'proto'
        proto_dir.mkdir()
        for name, content in protos.items():
            (proto_dir / name).write_text(content, encoding='utf-8')
        spec = Path(tmp) / 'spec.adoc'
        spec.write_text(spec_body, encoding='utf-8')
        checker = check_spec_protos.Checker(str(proto_dir))
        out = io.StringIO()
        with redirect_stdout(out):
            checker.check_spec(str(spec))
        return out.getvalue(), checker.errors_cnt


SIMPLE_PROTO = PROTO_HEADER + '''
message Foo {
  uint32 a = 1;
  string b = 2;
}
'''


class MessageTest(unittest.TestCase):

    def test_matching_definition_is_accepted(self):
        spec = block('message Foo {', '  uint32 a = 1;', '  string b = 2;', '}')
        _, errors = run_check(spec, {'foo.proto': SIMPLE_PROTO})
        self.assertEqual(errors, 0)

    def test_unknown_field_is_flagged(self):
        spec = block('message Foo {', '  uint32 a = 1;', '  string b = 2;',
                     '  bool c = 3;', '}')
        out, errors = run_check(spec, {'foo.proto': SIMPLE_PROTO})
        self.assertEqual(errors, 1)
        self.assertIn("field 'c = 3' is not defined in 'p4.v1.Foo'", out)

    def test_wrong_number_is_flagged_with_hint(self):
        spec = block('message Foo {', '  uint32 a = 5;', '  string b = 2;', '}')
        out, errors = run_check(spec, {'foo.proto': SIMPLE_PROTO})
        self.assertEqual(errors, 2)
        self.assertIn("did you mean 'a = 1'?", out)

    def test_missing_field_is_flagged(self):
        spec = block('message Foo {', '  uint32 a = 1;', '}')
        out, errors = run_check(spec, {'foo.proto': SIMPLE_PROTO})
        self.assertEqual(errors, 1)
        self.assertIn("field 'b = 2' of 'p4.v1.Foo' is missing from the spec", out)

    def test_deprecated_field_may_be_omitted(self):
        proto = PROTO_HEADER + 'message Foo {\n  uint64 id = 1 [deprecated=true];\n}\n'
        spec = block('message Foo {', '}')
        _, errors = run_check(spec, {'foo.proto': proto})
        self.assertEqual(errors, 0)

    def test_partial_snippet_does_not_report_missing_fields(self):
        spec = block('message Foo {', '  uint32 a = 1;')
        _, errors = run_check(spec, {'foo.proto': SIMPLE_PROTO})
        self.assertEqual(errors, 0)

    def test_partial_snippet_still_checks_shown_fields(self):
        spec = block('message Foo {', '  uint32 nope = 1;')
        _, errors = run_check(spec, {'foo.proto': SIMPLE_PROTO})
        self.assertEqual(errors, 1)

    def test_unknown_message_is_flagged(self):
        spec = block('message Bar {', '}')
        out, errors = run_check(spec, {'foo.proto': SIMPLE_PROTO})
        self.assertEqual(errors, 1)
        self.assertIn("message 'Bar' is not defined in the .proto files", out)

    def test_illustrative_message_is_ignored(self):
        spec = block('message MyNewPacketCounter {', '  uint32 bogus = 42;', '}')
        _, errors = run_check(spec, {'foo.proto': SIMPLE_PROTO})
        self.assertEqual(errors, 0)

    def test_duplicate_field_number_is_flagged(self):
        spec = block('message Foo {', '  uint32 a = 1;', '  uint32 a = 1;',
                     '  string b = 2;', '}')
        out, errors = run_check(spec, {'foo.proto': SIMPLE_PROTO})
        self.assertEqual(errors, 1)
        self.assertIn('field number 1 is used more than once', out)

    def test_field_inside_oneof_is_counted(self):
        proto = PROTO_HEADER + 'message G {\n  oneof kind {\n    uint32 x = 1;\n  }\n}\n'
        spec = block('message G {', '  oneof kind {', '    uint32 x = 1;', '  }', '}')
        _, errors = run_check(spec, {'foo.proto': proto})
        self.assertEqual(errors, 0)

    def test_map_and_qualified_fields_are_parsed(self):
        proto = PROTO_HEADER + '''
message H {
  map<string, uint32> counters = 1;
  .google.protobuf.Any payload = 2;
}
'''
        spec = block('message H {', '  map<string, uint32> counters = 1;',
                     '  .google.protobuf.Any payload = 2;', '}')
        _, errors = run_check(spec, {'foo.proto': proto})
        self.assertEqual(errors, 0)

    def test_field_with_options_is_parsed(self):
        proto = PROTO_HEADER + 'message Foo {\n  uint64 id = 1;\n}\n'
        spec = block('message Foo {', '  uint64 id = 1 [deprecated=true];', '}')
        _, errors = run_check(spec, {'foo.proto': proto})
        self.assertEqual(errors, 0)

    def test_multiple_messages_in_one_block(self):
        proto = PROTO_HEADER + '''
message Foo {
  uint32 a = 1;
}
message Bar {
  uint32 b = 2;
}
'''
        spec = block('message Foo {', '  uint32 a = 1;', '}', '',
                     'message Bar {', '  uint32 b = 2;', '}')
        _, errors = run_check(spec, {'foo.proto': proto})
        self.assertEqual(errors, 0)


class NestedTypeTest(unittest.TestCase):

    PROTOS = {
        'p4runtime.proto': PROTO_HEADER + '''
message Update {
  enum Type {
    INSERT = 1;
  }
}
''',
        'p4info.proto': 'syntax = "proto3";\npackage p4.config.v1;\n\n'
                        'enum Type {\n  OTHER = 0;\n}\n',
    }

    def test_nested_type_is_resolved_by_full_name(self):
        spec = block('message Update {', '  enum Type {', '    INSERT = 1;', '  }', '}')
        _, errors = run_check(spec, self.PROTOS)
        self.assertEqual(errors, 0)

    def test_nested_type_mismatch_names_the_right_type(self):
        spec = block('message Update {', '  enum Type {', '    INSERT = 2;', '  }', '}')
        out, errors = run_check(spec, self.PROTOS)
        self.assertEqual(errors, 2)
        self.assertIn("'p4.v1.Update.Type'", out)


class EnumTest(unittest.TestCase):

    PROTO = PROTO_HEADER + 'enum Code {\n  OK = 0;\n  BAD = 1;\n}\n'

    def test_matching_enum_is_accepted(self):
        spec = block('enum Code {', '  OK = 0;', '  BAD = 1;', '}')
        _, errors = run_check(spec, {'code.proto': self.PROTO})
        self.assertEqual(errors, 0)

    def test_wrong_enum_value_is_flagged(self):
        spec = block('enum Code {', '  OK = 0;', '  BAD = 2;', '}')
        _, errors = run_check(spec, {'code.proto': self.PROTO})
        self.assertEqual(errors, 2)


class BlockExtractionTest(unittest.TestCase):

    def test_source_block_with_space_is_recognized(self):
        spec = '[source, protobuf]\n----\nmessage Foo {\n  bool c = 3;\n}\n----\n'
        _, errors = run_check(spec, {'foo.proto': SIMPLE_PROTO})
        self.assertGreater(errors, 0)

    def test_other_source_blocks_are_ignored(self):
        spec = '[source,p4]\n----\nmessage Foo {\n  bool c = 3;\n}\n----\n'
        _, errors = run_check(spec, {'foo.proto': SIMPLE_PROTO})
        self.assertEqual(errors, 0)

    def test_text_format_example_is_ignored(self):
        spec = block('structured_annotations {', '  name: "Empty"', '}')
        _, errors = run_check(spec, {'foo.proto': SIMPLE_PROTO})
        self.assertEqual(errors, 0)


if __name__ == "__main__":
    unittest.main()
