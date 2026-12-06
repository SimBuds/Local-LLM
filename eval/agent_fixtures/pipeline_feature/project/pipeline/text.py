"""Text clean-up shared by the sources, the config and the filters."""


def clean(value):
    """Trim, and squeeze runs of whitespace to one space."""
    return " ".join(str(value).split())


def key(value):
    """The form two values are compared in."""
    return clean(value).lower()
