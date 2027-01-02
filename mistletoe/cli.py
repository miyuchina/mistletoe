import sys
import mistletoe
from argparse import ArgumentParser
from mistletoe import block_token, span_token


version_str = 'mistletoe [version {}]'.format(mistletoe.__version__)


def main(args):
    namespace = parse(args)
    if namespace.filenames:
        convert(namespace.filenames, namespace.renderer, namespace)
    else:
        interactive(namespace.renderer, namespace)


def convert(filenames, renderer, namespace=None):
    for filename in filenames:
        convert_file(filename, renderer, namespace)


def convert_file(filename, renderer, namespace=None):
    """
    Parse a Markdown file and dump the output to stdout.
    """
    try:
        with open(filename, 'r', encoding='utf-8') as fin:
            rendered = render(fin, renderer, namespace)
            sys.stdout.buffer.write(rendered.encode())
    except OSError:
        sys.exit('Cannot open file "{}".'.format(filename))


def interactive(renderer, namespace=None):
    """
    Parse user input, dump to stdout, rinse and repeat.
    Python REPL style.
    """
    _import_readline()
    _print_heading(renderer)
    contents = []
    more = False
    while True:
        try:
            prompt, more = ('... ', True) if more else ('>>> ', True)
            contents.append(input(prompt) + '\n')
        except EOFError:
            print('\n' + render(contents, renderer, namespace), end='')
            more = False
            contents = []
        except KeyboardInterrupt:
            print('\nExiting.')
            break


def parse(args):
    parser = ArgumentParser()
    parser.add_argument('-r', '--renderer', type=_import,
                        default='mistletoe.HtmlRenderer',
                        help='specify an importable renderer class')
    parser.add_argument('--exclude-table', action='store_true',
                        help='do not parse tables (a non-CommonMark extension)')
    parser.add_argument('--exclude-footnote', action='store_true',
                        help='do not parse footnotes (a non-CommonMark extension)')
    parser.add_argument('--exclude-strikethrough', action='store_true',
                        help='do not parse strikethrough (a non-CommonMark extension)')
    parser.add_argument('--only-commonmark', action='store_true',
                        help='parse CommonMark tokens only')
    parser.add_argument('-v', '--version', action='version', version=version_str)
    parser.add_argument('filenames', nargs='*',
                        help='specify an optional list of files to convert')
    return parser.parse_args(args)


# Tokens mistletoe parses that CommonMark does not specify.
_COMMONMARK_EXTRAS = (
    block_token.Table,
    block_token.Footnote,
    span_token.Strikethrough,
)


def excluded_tokens(namespace):
    """
    The extra tokens this invocation asked to leave out. None means the
    defaults: every token stays on.
    """
    if namespace is None:
        return ()
    if namespace.only_commonmark:
        return _COMMONMARK_EXTRAS
    chosen = []
    if namespace.exclude_table:
        chosen.append(block_token.Table)
    if namespace.exclude_footnote:
        chosen.append(block_token.Footnote)
    if namespace.exclude_strikethrough:
        chosen.append(span_token.Strikethrough)
    return tuple(chosen)


def render(iterable, renderer, namespace=None):
    """
    Render iterable, dropping the tokens excluded by namespace.

    remove_token runs inside the renderer's with block, so __exit__ resets
    the token lists afterwards and a later call is unaffected.
    """
    with renderer() as r:
        for token in excluded_tokens(namespace):
            if issubclass(token, block_token.BlockToken):
                block_token.remove_token(token)
            else:
                span_token.remove_token(token)
        return r.render(mistletoe.Document(iterable))


def _import(arg):
    import importlib
    try:
        cls_name, path = map(lambda s: s[::-1], arg[::-1].split('.', 1))
        module = importlib.import_module(path)
        return getattr(module, cls_name)
    except ValueError:
        sys.exit('[error] please supply full path to your custom renderer.')
    except ImportError:
        sys.exit('[error] cannot import module "{}".'.format(path))
    except AttributeError:
        sys.exit('[error] cannot find renderer "{}" from module "{}".'.format(cls_name, path))


def _import_readline():
    try:
        import readline  # noqa: F401
    except ImportError:
        print('[warning] readline library not available.')


def _print_heading(renderer):
    print('{} (interactive)'.format(version_str))
    print('Type Ctrl-D to complete input, or Ctrl-C to exit.')
    if renderer is not mistletoe.HtmlRenderer:
        print('Using renderer: {}'.format(renderer.__name__))
