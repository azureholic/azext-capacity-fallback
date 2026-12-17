"""Azure CLI argument registration."""

import argparse


def load_arguments(loader):
    """Register arguments needed by the initial command contracts."""
    with loader.argument_context("capacity-fallback preflight") as context:
        context.argument(
            "subscription", options_list=["--subscription"], type=str,
            help="Name or ID of subscription.",
        )
        context.ignore("_subscription")
        context.argument(
            "plan", options_list=["--plan"], type=str, required=True,
            help="Path to a YAML or JSON capacity plan.",
        )
        context.argument(
            "include_identifiers", options_list=["--include-identifiers"],
            action="store_true",
            help="Include subscription and workload identifiers in the private decision log.",
        )

    with loader.argument_context("capacity-fallback deploy") as context:
        context.argument(
            "subscription", options_list=["--subscription"], type=str,
            help="Name or ID of subscription.",
        )
        context.ignore("_subscription")
        context.argument(
            "plan", options_list=["--plan"], type=str, required=True,
            help="Path to a YAML or JSON capacity plan.",
        )
        context.argument(
            "params_file_mode",
            options_list=["--params-file-mode"],
            action="store_true",
            help=(
                "Use the plan's generated parameter file instead of inline placement placeholders."
            ),
        )
        context.argument(
            "skip_preflight",
            options_list=["--skip-preflight"],
            action="store_true",
            help=(
                "Skip access, quota, and zone checks; residency is still enforced. "
                "Zone mode 'any' requires pre-flight."
            ),
        )
        context.argument(
            "include_identifiers",
            options_list=["--include-identifiers"],
            action="store_true",
            help="Include subscription and workload identifiers in the private decision log.",
        )
        context.argument(
            "emit_request_draft",
            options_list=["--emit-request-draft"],
            action="store_true",
            help=(
                "Write a human-reviewed request draft for quota-blocked or exhausted runs; "
                "never file a request."
            ),
        )
        context.positional(
            "deployment_command",
            nargs=argparse.REMAINDER,
            help="Wrapped deployment command and arguments after '--'.",
        )

    with loader.argument_context("capacity-fallback explain") as context:
        context.argument(
            "log", options_list=["--log"], type=str, required=True,
            help="Path to an azcap decision log.",
        )
        context.argument(
            "markdown_file", options_list=["--markdown-file"], type=str, required=True,
            help="Markdown report destination.",
        )
