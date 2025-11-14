import argparse

from .. import GoodConf


def argparser_add_argument(parser: argparse.ArgumentParser, config: GoodConf):
    """Adds argument for config to existing argparser"""
    for field_name, field in config.__fields__.items():
        parser.add_argument(
            f"--{field_name.replace('_', '-')}",
            type=field.type_,
            default=field.default,
            help=field.description or f"{field_name} configuration option",
        )
