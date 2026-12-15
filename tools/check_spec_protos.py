#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2026 The P4 Language Consortium & Devansh Singh
#
# SPDX-License-Identifier: Apache-2.0

"""Check the protobuf snippets embedded in the P4Runtime spec against the .proto files.

The spec is the human-readable definition of P4Runtime and the .proto files are
the machine-readable one, so the two must not drift apart. Both are parsed, type
names are resolved (they can be nested, e.g. Update.Type), and field / enum value
names and numbers are compared.
"""

import argparse
from collections import namedtuple
from pathlib import Path
import re
import sys


Field = namedtuple('Field', ['name', 'number', 'deprecated', 'lineno'])
EnumValue = namedtuple('EnumValue', ['name', 'number', 'deprecated', 'lineno'])

P_PACKAGE = re.compile(r'^package\s+([\w.]+)\s*;')
P_DECLARATION = re.compile(r'^(message|enum|oneof|service|extend)\s+(\w*)\s*\{')
P_FIELD = re.compile(
    r'^(?:(?:repeated|optional|required)\s+)?[\w.<>, ]+?\s+(\w+)\s*=\s*(\d+)\s*(?:\[[^\]]*\])?\s*;')
P_ENUM_VALUE = re.compile(r'^(\w+)\s*=\s*(\d+)\s*(?:\[[^\]]*\])?\s*;')
P_SOURCE_BLOCK = re.compile(r'^\[source,\s*protobuf\]\s*$')

# Lines that look like fields but are not: options, reserved ranges, rpcs, ...
SKIPPED_KEYWORDS = ('option ', 'reserved ', 'extensions ', 'rpc ', 'import ',
                    'syntax =', 'package ')

# Types that the spec defines only to illustrate a concept, so there is nothing to
# compare them against in the .proto files.
ILLUSTRATIVE_TYPES = {'MyNewPacketCounter'}


class ProtoType:
    """A message or enum definition taken from a .proto file or a spec snippet."""

    def __init__(self, kind, fqn, lineno):
        self.kind = kind
        self.fqn = fqn
        self.lineno = lineno
        self.is_closed = False
        self.fields = []  # messages only
        self.values = []  # enums only

    @property
    def simple_name(self):
        return self.fqn.rsplit('.', 1)[-1]


class Parser:
    """Parses .proto source or a spec snippet into a flat list of ProtoType objects."""

    def __init__(self, lines, package='', line_offset=0):
        self.lines = lines
        self.package = package
        self.line_offset = line_offset
        self.types = []
        # every open brace gets a frame; None for blocks that are not message / enum
        self.stack = []
        self.parse()

    def lineno_of(self, index):
        return self.line_offset + index

    def parent_fqn(self):
        for t in reversed(self.stack):
            if t is not None:
                return t.fqn
        return self.package

    def innermost_type(self):
        for t in reversed(self.stack):
            if t is not None:
                return t
        return None

    def parse(self):
        for index, line in enumerate(self.lines):
            stripped = line.strip()
            if not stripped or stripped.startswith('//'):
                continue
            m = P_PACKAGE.match(stripped)
            if m:
                self.package = m.group(1)
                continue
            # brace counting must not be fooled by a trailing comment
            code = stripped.split('//', 1)[0]
            m = P_DECLARATION.match(stripped)
            if m:
                parent = self.parent_fqn()
                fqn = '{}.{}'.format(parent, m.group(2)) if parent else m.group(2)
                t = ProtoType(m.group(1), fqn, self.lineno_of(index))
                self.types.append(t)
                self.stack.append(t)
            else:
                for _ in range(code.count('{')):
                    self.stack.append(None)
            inner = self.innermost_type()
            if inner is not None and not m:
                if inner.kind == 'message' and not stripped.startswith(SKIPPED_KEYWORDS):
                    fm = P_FIELD.match(stripped)
                    if fm:
                        inner.fields.append(Field(
                            fm.group(1), int(fm.group(2)), 'deprecated' in stripped,
                            self.lineno_of(index)))
                elif inner.kind == 'enum' and not stripped.startswith('option '):
                    em = P_ENUM_VALUE.match(stripped)
                    if em:
                        inner.values.append(EnumValue(
                            em.group(1), int(em.group(2)), 'deprecated' in stripped,
                            self.lineno_of(index)))
            for _ in range(code.count('}')):
                if not self.stack:
                    break  # unbalanced snippet, nothing sane to do
                t = self.stack.pop()
                if t is not None:
                    t.is_closed = True


class ProtoIndex:
    """All types defined in the .proto files, keyed by fully-qualified name."""

    def __init__(self):
        self.types = {}

    def build_from(self, proto_dir):
        for path in sorted(Path(proto_dir).rglob('*.proto')):
            with open(path, 'r', encoding='utf-8') as f:
                parser = Parser(f.read().splitlines())
            for t in parser.types:
                self.types.setdefault(t.fqn, t)

    def resolve(self, local_fqn, kind):
        """Every proto type of the given kind whose name ends with local_fqn.

        The spec shows types with a partial name (e.g. Update.Type), so the match
        is done on the trailing components of the fully-qualified name.
        """
        suffix = '.' + local_fqn
        return [t for fqn, t in self.types.items()
                if t.kind == kind and (fqn == local_fqn or fqn.endswith(suffix))]


def protobuf_blocks(lines):
    """Yields (line number of the first content line, content lines) for each
    [source,protobuf] block in the spec."""
    i = 0
    while i < len(lines):
        if not P_SOURCE_BLOCK.match(lines[i]):
            i += 1
            continue
        j = i + 1
        while j < len(lines) and lines[j].strip() != '----':
            j += 1
        k = j + 1
        while k < len(lines) and lines[k].strip() != '----':
            k += 1
        yield j + 2, lines[j + 1:k]
        i = k + 1


class Checker:
    def __init__(self, proto_dir):
        self.index = ProtoIndex()
        self.index.build_from(proto_dir)
        self.errors_cnt = 0

    def error(self, path, lineno, description):
        print('Error in file {} at line {}: {}.'.format(path, lineno, description))
        self.errors_cnt += 1

    def check_spec(self, path):
        with open(path, 'r', encoding='utf-8') as f:
            lines = f.read().splitlines()
        for block_start, block in protobuf_blocks(lines):
            parser = Parser(block, line_offset=block_start)
            for t in parser.types:
                self.check_type(path, t)

    def check_duplicates(self, path, t):
        if t.kind != 'message':
            return
        seen = set()
        for f in t.fields:
            if f.number in seen:
                self.error(path, f.lineno,
                           "field number {} is used more than once in '{}'".format(
                               f.number, t.fqn))
            seen.add(f.number)

    def hint(self, name, number, proto_members):
        for m in proto_members:
            if m.name == name or m.number == number:
                return " (did you mean '{} = {}'?)".format(m.name, m.number)
        return ''

    def problems(self, spec_type, proto_type):
        """Everything that differs between a spec snippet and a proto definition."""
        out = []
        if spec_type.kind == 'message':
            members = 'field'
            spec_members, proto_members = spec_type.fields, proto_type.fields
        else:
            members = 'value'
            spec_members, proto_members = spec_type.values, proto_type.values
        known = {(m.name, m.number) for m in proto_members}
        shown = {(m.name, m.number) for m in spec_members}
        for m in spec_members:
            if (m.name, m.number) in known:
                continue
            out.append((m.lineno, "{} '{} = {}' is not defined in '{}'{}".format(
                members, m.name, m.number, proto_type.fqn,
                self.hint(m.name, m.number, proto_members))))
        if spec_type.is_closed:
            for m in proto_members:
                if m.deprecated or (m.name, m.number) in shown:
                    continue
                out.append((spec_type.lineno, "{} '{} = {}' of '{}' is missing from the spec".format(
                    members, m.name, m.number, proto_type.fqn)))
        return out

    def check_type(self, path, t):
        self.check_duplicates(path, t)
        if t.simple_name in ILLUSTRATIVE_TYPES:
            return
        candidates = self.index.resolve(t.fqn, t.kind)
        if not candidates:
            self.error(path, t.lineno,
                       "{} '{}' is not defined in the .proto files".format(t.kind, t.fqn))
            return
        # Several proto types can share a trailing name (e.g. Type): the snippet is
        # fine as long as it is consistent with one of them.
        best = min((self.problems(t, c) for c in candidates), key=len)
        for lineno, problem in best:
            self.error(path, lineno, problem)


def main():
    parser = argparse.ArgumentParser(
        description='Check the protobuf snippets of the spec against the .proto files')
    parser.add_argument('spec', metavar='SPEC', type=str, help='Input Asciidoc file')
    parser.add_argument('proto_dir', metavar='PROTO_DIR', type=str,
                        help='Directory containing the .proto files')
    args = parser.parse_args()

    if not Path(args.spec).is_file():
        print("'{}' is not a valid file path".format(args.spec))
        sys.exit(1)
    if not Path(args.proto_dir).is_dir():
        print("'{}' is not a valid directory path".format(args.proto_dir))
        sys.exit(1)

    checker = Checker(args.proto_dir)
    checker.check_spec(args.spec)

    print('**********')
    print('Errors found: {}'.format(checker.errors_cnt))
    sys.exit(0 if checker.errors_cnt == 0 else 2)


if __name__ == '__main__':
    main()
