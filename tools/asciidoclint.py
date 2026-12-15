#!/usr/bin/env python3

# Copyright 2024 Davide Scano
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#   http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# SPDX-License-Identifier: Apache-2.0


# DISCLAIMER: This is a work in progress. This linter was written specifically
# for the P4Runtime specification document and may not be useful for other
# AsciiDoc documents, as it may be making some assumptions as to how the document
# was written.




import argparse
from collections import namedtuple
import json
import os.path
import re
import sys
import traceback


DEFAULT_CONF = 'asciidocint.conf.json'
LINE_WRAP_LENGTH = 80


parser = argparse.ArgumentParser(description='Lint tool for Asciidoc code')
parser.add_argument('files', metavar='FILE', type=str, nargs='+',
                    help='Input files')
parser.add_argument('--conf', type=str,
                    help='Configuration file for lint tool')


class AsciidocFmtError(Exception):
    def __init__(self, filename, lineno, description):
        self.filename = filename
        self.lineno = lineno
        self.description = description

    def __str__(self):
        return "Unexpected Asciidoc code in file {} at line {}: {}".format(
            self.filename, self.lineno, self.description)


class LintState:
    def __init__(self):
        self.errors_cnt = 0

    def error(self, filename, lineno, line, description):
        # TODO: print line later?
        print("Error in file {} at line {}: {}.".format(filename, lineno, description))
        self.errors_cnt += 1


lint_state = LintState()


class LintConf:
    class BadConfException(Exception):
        def __init__(self, what):
            self.what = what

        def __str__(self):
            return self.what


    def __init__(self):
        self.keywords = {}

    def build_from(self, conf_fp):
        try:
            conf_d = json.load(conf_fp)
            for entry in conf_d['keywords']:
                category = entry['category']
                for keyword in entry['keywords']:
                    if keyword in self.keywords:
                        raise LintConf.BadConfException(
                            "Keyword '{}' is present multiple times in configuration".format(
                                keyword))
                    self.keywords[keyword] = category
        except json.JSONDecodeError:
            print("Provided configuration file is not a valid JSON file")
            sys.exit(1)
        except KeyError:
            print("Provided JSON configuration file has missing attributes")
            traceback.print_exc()
            sys.exit(1)
        except LintConf.BadConfException as e:
            print(str(e))
            sys.exit(1)


lint_conf = LintConf()


class Context:
    """A context is an object that is used to determine whether a specific "checker" (check_*
    method) should visit a given line."""

    def enter(self, line, filename, lineno):
        """Called before visiting a line.
        Returns True iff the checker should visit the given line.
        """
        return True

    def exit(self, line, filename, lineno):
        """Called after visiting a line."""
        pass

    def finalize(self, filename, lineno):
        """Called after visiting the last line of the file."""
        pass


class ContextSkipBlocks(Context):
    """A context used to only visit Asciidoc code outside of blocks."""

    Block = namedtuple('Block', ['num_tildes', 'name'])

    def __init__(self):
        self.p_block = re.compile(r'^ *(?P<tildes>~+) *(?:(?P<cmd>Begin|End)(?: +))?(?P<name>\w+)?')
        self.p_listing = re.compile(r'^-{4,}\s*$')
        self.p_table = re.compile(r'^\|={3,}\s*$')
        self.p_block_attr = re.compile(r'^\[.*\]\s*$')
        self.blocks_stack = []
        self.in_listing = False
        self.in_table = False

    def enter(self, line, filename, lineno):
        if self.p_listing.match(line):
            self.in_listing = not self.in_listing
            return False
        if self.in_listing:
            return False
        if self.p_table.match(line):
            self.in_table = not self.in_table
            return False
        if self.in_table:
            return False
        if self.p_block_attr.match(line):
            return False
        m = self.p_block.match(line)
        if m:
            num_tildes = len(m.group("tildes"))
            has_begin = m.group("cmd") == "Begin"
            has_end = m.group("cmd") == "End"
            blockname = m.group("name")

            if has_begin:
                self.blocks_stack.append(self.Block(num_tildes, blockname))
                return False
            if has_end:
                if not self.blocks_stack:
                    raise AsciidocFmtError(filename, lineno, "Block end line but no block was begun")
                expected = self.blocks_stack.pop()
                if num_tildes != expected.num_tildes or blockname != expected.name:
                    raise AsciidocFmtError(
                        filename, lineno,
                        "Block end line does not match last visited block begin line")
                return False
            if blockname is None:
                if not self.blocks_stack:
                    raise AsciidocFmtError(filename, lineno, "Block end line but no block was begun")
                expected = self.blocks_stack.pop()
                if num_tildes != expected.num_tildes:
                    raise AsciidocFmtError(
                        filename, lineno,
                        "Block end line does not match last visited block begin line")
                return False
            self.blocks_stack.append(self.Block(num_tildes, blockname))
            return False
        if self.blocks_stack:
            return False
        return True

    def finalize(self, filename, lineno):
        if self.in_listing:
            raise AsciidocFmtError(filename, lineno, "Listing block is never closed")
        if self.in_table:
            raise AsciidocFmtError(filename, lineno, "Table is never closed")
        if self.blocks_stack:
            raise AsciidocFmtError(filename, lineno, "Block is never closed")


class ContextSkipVerbatim(Context):
    """A context used to only visit Asciidoc code outside of verbatim blocks (listing, literal
    and passthrough), where markup such as cross references is not interpreted."""

    def __init__(self):
        self.p_delim = re.compile(r'^(?P<char>[-.+]{4,})\s*$')
        self.delim_char = None

    def enter(self, line, filename, lineno):
        m = self.p_delim.match(line)
        if m:
            char = m.group("char")[0]
            if self.delim_char is None:
                self.delim_char = char
            elif self.delim_char == char:
                self.delim_char = None
            return False
        return self.delim_char is None


# TODO: would "skip metadata" be more generic?
class ContextAfterTitle(Context):
    """A context used to visit only Asciidoc code after the AsciiDoc document title (^= ...).
    """

    def __init__(self, *args):
        self.title_found = False
        self.p_title = re.compile(r'^ *=+ ')

    def enter(self, line, filename, lineno):
        if self.title_found:
            return True
        self.title_found = self.p_title.match(line) is not None
        return False


class ContextSkipHeadings(Context):
    """A context used to skip AsciiDoc headings (lines starting with =)."""

    def __init__(self, *args):
        self.p_headings = re.compile(r'^ *=+')

    def enter(self, line, filename, lineno):
        return self.p_headings.match(line) is None


class ContextCompose(Context):
    """A special context used to combine an arbitrary number of contexts."""

    def __init__(self, *args):
        self.contexts = list(args)

    def enter(self, line, filename, lineno):
        res = True
        for c in self.contexts:
            # we use a short-circuit on purpose, if a context returns False we do not even enter
            # subsequent contexts. This has some implications on how contexts are used.
            res = res and c.enter(line, filename, lineno)
        return res

    def exit(self, line, filename, lineno):
        for c in self.contexts:
            c.exit(line, filename, lineno)

    def finalize(self, filename, lineno):
        for c in self.contexts:
            c.finalize(filename, lineno)


def foreach_line(path, context, fn):
    """Iterate over every line in the file. For each line, call fn iff the enter method of the
    provided context returns True."""
    lineno = 1
    with open(path, 'r', encoding='utf-8') as f:
        for line in f:
            if context.enter(line, path, lineno):
                fn(line, lineno)
            lineno += 1
            context.exit(line, path, lineno)
    context.finalize(path, lineno)


def check_line_wraps(path):
    def check(line, lineno):
        if "http" in line:  # TODO: we can probably do better than this
            return
        if len(line) > LINE_WRAP_LENGTH + 1:  # +1 for the newline characted
            lint_state.error(path, lineno, line,
                             "is more than {} characters long".format(LINE_WRAP_LENGTH))

    foreach_line(path,
                 ContextCompose(ContextAfterTitle(), ContextSkipBlocks(), ContextSkipHeadings()),
                 check)


def check_trailing_whitespace(path):
    def check(line, lineno):
        stripped = line.rstrip('\n')
        if stripped and stripped[-1].isspace():
            lint_state.error(path, lineno, line, "trailing whitespace")

    foreach_line(path, Context(), check)


def check_keywords(path):
    def check(line, lineno):
        for word in line.split():
            if word not in lint_conf.keywords:
                continue
            category = lint_conf.keywords[word]
            lint_state.error(
                path, lineno, line,
                "'{}' is a known keyword ({}), highlight it with backticks".format(word, category))

    foreach_line(path, ContextCompose(ContextAfterTitle(), ContextSkipBlocks()), check)


def check_xrefs(path):
    p_anchor_attr = re.compile(r'^\[#(?P<id>[^.,\]]+)')
    p_anchor_inline = re.compile(r'\[\[(?P<id>[^,\]]+)(?:,[^\]]*)?\]\]')
    p_anchor_macro = re.compile(r'anchor:(?P<id>[^\[\s]+)\[')
    p_ref = re.compile(r'<<(?P<target>[^>,]+)(?:,[^>]*)?>>')
    p_xref = re.compile(r'xref:(?P<target>[^\[\s]+)\[')

    anchors = {}

    def collect(line, lineno):
        for p in (p_anchor_attr, p_anchor_inline, p_anchor_macro):
            for m in p.finditer(line):
                anchor_id = m.group('id')
                if anchor_id in anchors:
                    lint_state.error(path, lineno, line,
                                     "anchor '{}' is already defined at line {}".format(
                                         anchor_id, anchors[anchor_id]))
                else:
                    anchors[anchor_id] = lineno

    # anchors may be defined after the references that use them, hence the two passes
    foreach_line(path, ContextSkipVerbatim(), collect)

    def check(line, lineno):
        targets = [m.group('target') for m in p_ref.finditer(line)]
        targets += [m.group('target') for m in p_xref.finditer(line)]
        for target in targets:
            if target.startswith('#'):
                target = target[1:]
            if re.search(r'\s', target) or '.adoc' in target or '://' in target:
                continue  # natural xref, inter-document xref or URL
            if target not in anchors:
                lint_state.error(path, lineno, line,
                                 "reference to undefined anchor '{}'".format(target))

    foreach_line(path, ContextSkipVerbatim(), check)


def check_inline_code(path):
    p_span = re.compile(r'`(?P<content>[^`]*)`')

    def check(line, lineno):
        # an escaped backtick is not a span delimiter, mask it before counting
        line = re.sub(r'\\`', '\x00', line)
        if line.count('`') % 2 != 0:
            lint_state.error(path, lineno, line,
                             "unbalanced backticks, code span is not closed on the same line")
            return
        for m in p_span.finditer(line):
            content = m.group('content')
            if content and content != content.strip():
                lint_state.error(path, lineno, line,
                                 "code span should not have leading or trailing spaces")

    foreach_line(path, ContextSkipVerbatim(), check)


def check_tabs(path):
    def check(line, lineno):
        if '\t' in line:
            lint_state.error(path, lineno, line, "tab character, use spaces")

    foreach_line(path, ContextSkipVerbatim(), check)


def process_one(path):
    check_line_wraps(path)
    check_trailing_whitespace(path)
    check_keywords(path)
    check_xrefs(path)
    check_inline_code(path)
    check_tabs(path)


def main():
    args = parser.parse_args()

    for f in args.files:
        if not os.path.isfile(f):
            print("'{}' is not a valid file path".format(f))
            sys.exit(1)
        _, ext = os.path.splitext(f)
        if ext != ".adoc":
            print("'{}' does not have an .adoc extension".format(f))
            sys.exit(1)

    conf_path = None
    if args.conf is not None:
        if not os.path.isfile(args.conf):
            print("'{}' is not a valid file path".format(args.conf))
            sys.exit(1)
        conf_path = args.conf
    elif os.path.isfile(DEFAULT_CONF):  # search working directory
        conf_path = DEFAULT_CONF
    else:  # search directory of Python script
        this_dir = os.path.dirname(os.path.abspath(__file__))
        path = os.path.join(this_dir, DEFAULT_CONF)
        if os.path.isfile(path):
            conf_path = path

    if conf_path is not None:
        with open(conf_path, 'r') as conf_fp:
                lint_conf.build_from(conf_fp)

    for f in args.files:
        try:
            process_one(f)
        except AsciidocFmtError as e:
            print(e)

    errors_cnt = lint_state.errors_cnt
    print("**********")
    print("Errors found: {}".format(errors_cnt))
    rc = 0 if errors_cnt == 0 else 2
    sys.exit(rc)


if __name__ == '__main__':
    main()
