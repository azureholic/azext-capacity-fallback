"""Native Azure CLI extension package for capacity-aware VM placement."""

from azure.cli.core import AzCommandsLoader
from azure.cli.core.commands import CliCommandType

from ._help import helps  # noqa: F401  # pylint: disable=unused-import


class CapacityFallbackCommandsLoader(AzCommandsLoader):
    """Load the az capacity-fallback command group."""

    def __init__(self, cli_ctx=None):
        command_type = CliCommandType(operations_tmpl="azext_capacity_fallback.custom#{}")
        super().__init__(cli_ctx=cli_ctx, custom_command_type=command_type)

    def load_command_table(self, args):
        from .commands import load_command_table

        load_command_table(self, args)
        return self.command_table

    def load_arguments(self, command):  # pylint: disable=unused-argument
        from ._params import load_arguments

        load_arguments(self)


COMMAND_LOADER_CLS = CapacityFallbackCommandsLoader
