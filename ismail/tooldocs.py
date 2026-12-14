"""What an agent reads about each op as an MCP tool, from the op's own docstring, in one place (hq:D-257).

An op documents its arguments in an `Args:` block at the end of its docstring, one `name: what it is` entry per
argument, a longer entry's further lines indented under it:

    Args:
        stem: the stem whose metrics to show: 'mix', or a stem the comparison holds (cmp_summary lists them).
        id: a stored comparison's id (cmp_list); default the latest.

The MCP server (mcp_server._wrap) puts each entry in that argument's schema description and leaves the block out of
the tool description, so an agent reads each fact once. An argument with no entry takes COMMON's line for its name;
COMMON holds only names that mean the same in every op. `python -m ismail help <op>` still prints the whole
docstring. tests/test_tooldocs.py holds the ops to it.
"""
import inspect
import re

COMMON = {
    'project': "Song name ('my_song', in the songs folder) or a project folder path.",
    'scene': "Scene name: a folder a running stage server serves (stage_status lists them).",
    'scenes': "A song's scenes folder, one subfolder per scene.",
}

_ARGS = re.compile(r'^Args:\s*$', re.M)
_ENTRY = re.compile(r'^ {4}(\w+):\s*(.*)$')


def split(fn):
    """(tool description, {argument: its own description}) from fn's docstring. With no Args block the description
    is the whole docstring and the dict is empty."""
    doc = inspect.getdoc(fn) or ''
    m = None
    for m in _ARGS.finditer(doc):
        pass
    if m is None:
        return doc, {}
    args, cur = {}, None
    for line in doc[m.end():].splitlines():
        e = _ENTRY.match(line)
        if e:
            cur = e.group(1)
            args[cur] = e.group(2).strip()
        elif cur and line.startswith(' ' * 5):
            args[cur] += ' ' + line.strip()
        elif line.strip():
            cur = None
    return doc[:m.start()].rstrip(), args


def params(fn):
    """{argument: description or None} for every argument of fn, from its Args block, else COMMON."""
    _, args = split(fn)
    return {p: args.get(p) or COMMON.get(p) for p in inspect.signature(fn).parameters}
