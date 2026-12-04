"""The kinds of node a map can hold, one class each.

A node of content/events.json says which kind it is ("type") and gives that
kind's settings. Everything that differs between kinds lives in the kind's class
(base.NodeType): the settings it asks for, how its stanza and rewards look, what
happens when it is started or claimed. The rest of the server, the content
gatherer and the editor only ask the kind, so a new kind is one new file here:

    @register
    class Penalties(NodeType):
        name = "penalties"
        fields = (Field("goals", "Goals to score", default=3),)
        ...

and an import of it below. It then shows in the editor with a form made from its
fields, and the file's checks apply to it.
"""
KINDS = {}      # {type name: kind}, in the order the editor offers them


def register(cls):
    KINDS[cls.name] = cls()
    return cls


def kind(node_or_type):
    """The kind of a node (or of a type name); KeyError if there is none."""
    return KINDS[node_or_type if isinstance(node_or_type, str) else node_or_type["type"]]


from . import drill, player, locked, match, pack  # noqa: E402,F401  (each registers itself)
