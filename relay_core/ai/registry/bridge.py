"""Approved app read tools for one incoming message, run for its sender outside a Relay AI run. The tools and their
ToolContext are the ones the Relay AI builds for that message; approval, audience and code hash are checked again on
every call. A tool runs as the User that the `relay_contact_user` hook maps the sender to, and only when there is one."""
import dataclasses
from dataclasses import dataclass

import frappe

from relay_core.ai.registry.context import NO_LINKED_USER, ToolContext, linked_user
from relay_core.ai.registry.tool import RelayTool


class Refused(ValueError):
    """The tool may not run now; the message is safe to show the caller."""


@dataclass(frozen=True)
class OfferedTool:
    key: str
    tool: RelayTool
    context: ToolContext


def message_tools(name: str) -> dict[str, OfferedTool]:
    """{key: tool} of the enabled skills that could answer the message, with the sender scope each skill builds. Only
    approved customer read tools of a skill's `allowed_tools` are offered; the first skill by name wins a key. A sender
    without a linked user gets no tools."""
    from relay_core.ai.matching import candidates
    from relay_core.ai.registry.builtin import is_builtin
    from relay_core.ai.registry.tool import offered
    from relay_core.ai.service import context
    message = frappe.get_doc('Relay Message', name)
    skills = candidates(message)
    if not skills:
        raise Refused('No enabled AI skill serves this message')
    found, problems = {}, []
    for skill in skills:
        try:
            user, business, scope = context(skill, message, automation=False)
        except (ValueError, frappe.PermissionError, frappe.DoesNotExistError) as error:
            problems.append(str(error))
            continue
        tool_user = linked_user(scope)
        if not tool_user:
            problems.append(NO_LINKED_USER)
            continue
        context_of_skill = ToolContext(run=None, skill=skill, user=user, business=tuple(business), scope=scope,
                                       channel=scope.get('provider', ''), tool_user=tool_user)
        for key, tool in offered(skill):
            if tool.kind == 'read' and not is_builtin(tool):
                found.setdefault(key, OfferedTool(key, tool, context_of_skill))
    if problems and len(problems) == len(skills):
        raise Refused(NO_LINKED_USER if NO_LINKED_USER in problems else problems[0][:300])
    return found


def run(offered: OfferedTool, arguments: dict, deadline: float):
    """The tool's result, run as the sender's linked user after the approval, audience, code hash and user checks at
    call time."""
    from relay_core.ai.registry.tool import load
    from relay_core.ai.tools import as_user
    try:
        tool = load(offered.key, offered.context.skill, 'customer')
        user = offered.context.check_tool_user()
    except ValueError as error:
        raise Refused(str(error)) from None
    with as_user(user):
        return tool(arguments, dataclasses.replace(offered.context, deadline=deadline))
