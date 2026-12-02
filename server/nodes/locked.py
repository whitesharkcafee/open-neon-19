from . import register
from .base import NodeType


@register
class Locked(NodeType):
    """A place on the map with nothing to play yet."""
    name = "locked"
    label = "Locked (nothing yet)"
    icon = "MATCH"
    stanza_type = 1
    titled = False
