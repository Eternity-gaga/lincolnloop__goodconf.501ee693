import argparse
from contextlib import contextmanager
from typing import List
from collections.abc import Generator

from .. import GoodConf
from .argparse import argparser_add_argument


@contextmanager
def load_config_from_cli(config: GoodConf, argv: list[str]) ->Generator[
    list[str], None, None]:
    """Loads config, checking CLI arguments for a config file"""
    """TODO: Implement this function"""
    parser = argparse.ArgumentParser()
    argparser_add_argument(parser, config)
    args, remaining_argv = parser.parse_known_args(argv[1:])
    if args.config:
        config.load(args.config)
    yield remaining_argv


def execute_from_command_line_with_config(config: GoodConf, argv: list[str]):
    """Load's config then runs Django's execute_from_command_line"""
    with load_config_from_cli(config, argv) as args:
        from django.core.management import execute_from_command_line

        execute_from_command_line(args)
