"""The results a flow can end with, and which of them need a person to look. Pure functions."""
from relay_core.flows import waiting
from relay_core.flows.campaign_runs import HANDED_OVER, NOT_DELIVERED, NOT_REMINDED, OPTED_OUT, STOPPED

LATE = 'Answered late'
WROTE = 'Wrote a message'  # Words or a file beside the answers; no result changes by them.
URGENT = ('orange', 'red')
ALWAYS = (LATE, WROTE, NOT_DELIVERED, NOT_REMINDED, HANDED_OVER, STOPPED)  # Unless the manager took the tick away.


def outcomes(nodes) -> list[str]:
    """The results the steps name, in reading order."""
    named = []
    for node in nodes:
        if node['kind'] in ('end', 'handoff'):
            named.append(node.get('outcome') or (HANDED_OVER if node['kind'] == 'handoff' else ''))
        named += [limit.get('outcome') for limit in waiting.limits(node)]
    return list(dict.fromkeys(name for name in named if name))


def ticks(nodes, settings: dict) -> dict[str, bool]:
    """{result: needs attention} for every result a person can get, with the flow's own ticks and the default of the rest."""
    given, colors = settings.get('attention') or {}, settings.get('colors') or {}
    names = [*outcomes(nodes), *(name for name in (*ALWAYS, OPTED_OUT) if name != HANDED_OVER)]
    return {name: given.get(name, name in ALWAYS or colors.get(name) in URGENT) for name in dict.fromkeys(names)}


def result_of(nodes, step: str) -> str:
    """The result a person gets who answers every question from this step on; '' where the steps divide."""
    places, seen = {node['id']: index for index, node in enumerate(nodes)}, set()
    index = places.get(step)
    while index is not None and index < len(nodes) and index not in seen:
        seen.add(index)
        node = nodes[index]
        if node['kind'] in ('end', 'handoff'):
            return node.get('outcome') or (HANDED_OVER if node['kind'] == 'handoff' else '')
        if node['kind'] == 'condition':
            return ''
        index = places[node['next']] if node.get('next') else index + 1
    return ''


def used(nodes) -> list[dict]:
    """The steps without those nothing leads to any more, such as the question of a button that is gone."""
    from relay_core.flows.contracts import successors
    places = {node['id']: index for index, node in enumerate(nodes)}
    pending, found = [0], {0}
    while pending:
        index = pending.pop()
        limits = [places[limit['next']] for limit in waiting.limits(nodes[index]) if limit.get('next')]
        for target in (*successors(nodes[index], index, places), *limits):
            if target < len(nodes) and target not in found:
                found.add(target)
                pending.append(target)
    return [node for index, node in enumerate(nodes) if index in found]
