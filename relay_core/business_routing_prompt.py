"""Only for jobs that were queued before Relay stopped asking a contact for the business; a later release removes it."""


def dispatch(action):
    """Settle the question that was never sent, as the recovery does."""
    from relay_core.messaging import reconcile
    return reconcile(action)
