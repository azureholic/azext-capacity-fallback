"""CLI boundary handlers for commands under active development."""

from knack.log import get_logger

from .engine.plan import PlanError, PlanReadError, load_plan

logger = get_logger(__name__)


def _validate_plan(path, subscription=None):
    try:
        return load_plan(path, explicit_subscription_id=subscription)
    except PlanError as error:
        logger.error("Invalid capacity plan: %s", error)
        raise SystemExit(2) from None
    except PlanReadError:
        logger.error("Could not read the capacity plan file.")
        raise SystemExit(21) from None


def _unavailable(command):
    logger.error(
        "The %s command is registered for help and validation; its capacity provider "
        "and execution are not implemented yet.",
        command,
    )
    raise SystemExit(21)


# Azure CLI injects `cmd` into custom command handlers as part of this signature.
def preflight(cmd, plan, subscription=None):  # pylint: disable=unused-argument
    """Validate a plan before provider-backed pre-flight is implemented."""
    _validate_plan(plan, subscription)
    _unavailable("preflight")


def deploy(cmd, plan, subscription=None):  # pylint: disable=unused-argument
    """Validate a plan before the deployment runner is implemented."""
    _validate_plan(plan, subscription)
    _unavailable("deploy")


def explain(cmd, log, markdown_file):  # pylint: disable=unused-argument
    """Declare the offline report contract before its renderer is implemented."""
    if not log or not markdown_file:
        logger.error("A decision log and Markdown destination are required.")
        raise SystemExit(2)
    _unavailable("explain")
