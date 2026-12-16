"""Azure CLI command registration."""


def load_command_table(loader, _args):
    """Register supported public command names."""
    with loader.command_group("capacity-fallback") as group:
        group.custom_command("preflight", "preflight")
        group.custom_command("deploy", "deploy")
        group.custom_command("explain", "explain")
