class ActivityNotStored(Exception):
    """
    An incoming activity was handled (or deliberately ignored) without storing it.
    The inbox task treats it as done instead of retrying.
    """
