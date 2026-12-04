"""What every kind of map node is made of (see __init__.py for adding one)."""
from dataclasses import dataclass

# Numbers a node's id is kept within: its entry in the rewards database is PREVIEWS
# plus its id, and a component it places on the map is COMPONENTS plus its id.
MAX_ID = 99999
COMPONENTS = 100000
PREVIEWS = 900000


@dataclass(frozen=True)
class Field:
    """One setting of a node: what the file holds, and how the editor asks for it.

    type    "int" (a whole number, zero or more), "text", or "list" (a pack's
            contents; the kind checks it)
    widget  how the editor asks: "" a plain input, or "drill", "goal", "card", "team" and "contents",
            pickers of its own (a picker may also set fields listed as hidden);
            "fixture" is a hidden season the editor takes by itself, for a match
    group   neighbouring fields of one group share a row of the form
    hidden  set by a picker, not shown
    optional  may be left out of the file (the kind then takes the default)
    options   for a choice: what each number, from 0, stands for
    limits    (least, most) a number may be
    """
    key: str
    label: str
    type: str = "int"
    default: object = None
    widget: str = ""
    group: str = ""
    hidden: bool = False
    optional: bool = False
    options: tuple = ()
    limits: tuple = ()


@dataclass(frozen=True)
class Currency:
    """Something a node pays that shows in its reward panel."""
    name: str           # as the game's currency configuration names it: COIN, XP
    amount: int


@dataclass(frozen=True)
class Card:
    card: int           # a player card id


@dataclass(frozen=True)
class Component:
    """A layout a node places on the map beside its button."""
    stanza: int         # its stanza id
    name: str           # its stanza name, after the event's
    x: int
    y: int
    resource: str       # the layout's resource name
    data: dict          # the variables it is given


@dataclass(frozen=True)
class SeasonSpec:
    """What a node needs of the released data's season (proto_SEASONS)."""
    season: int
    scenario: int
    energy: int
    coins: int
    xp: int
    # A match sets how it stands at its start; None leaves the released data's.
    start: object = None        # a MatchStart


@dataclass(frozen=True)
class MatchStart:
    scenario: int               # the id of the scenario written for the node
    opponent: int               # team id
    rating: int                 # the opponent's overall, as the panel shows it
    home_score: int             # the manager's side
    away_score: int
    half: int                   # 0 first, 1 second
    minutes: int


class NodeType:
    """A kind of node. Subclass it, set the class attributes, override what the
    kind does, and register it. Nodes reach the methods as `placed`: an
    events.Placed, which holds the node, its chapter and its event."""
    name = ""                   # the node's "type" in content/events.json
    label = ""                  # what the editor calls it
    icon = "CONE"               # the icon a new node gets
    stanza_type = 1             # the client's stanzaType (campaigns.py)
    challenge_type = 0          # its season's Challenge.type (seasons.py)
    titled = True               # takes a title and description of its own
    fields: tuple = ()
    unique: tuple = ()          # fields no two nodes of the file may give the same value

    # --- the file -------------------------------------------------------------
    def problems(self, node: dict) -> list:
        """What is wrong with a node's own settings, in words."""
        found = []
        for field in self.fields:
            if field.type != "int" or (field.optional and field.key not in node):
                continue
            least, most = field.limits or (0, len(field.options) - 1 if field.options else None)
            if not isinstance(node.get(field.key), int) or isinstance(node[field.key], bool) or node[field.key] < 0:
                found.append(f"{field.key} must be a whole number")
            elif node[field.key] < least or (most is not None and node[field.key] > most):
                found.append(f"{field.key} must be from {least} to {most}")
        return found + self.check(node)

    def check(self, node: dict) -> list:
        return []

    # --- the map --------------------------------------------------------------
    def stanza_head(self, node: dict) -> bytes:
        """Fields of the node's stanza that come before its schedule."""
        return b""

    def stanza_state(self, node: dict, unlocked: bool, done: bool) -> bytes:
        """Fields of the node's stanza that come after what is open and won."""
        return b""

    def components(self, node: dict) -> list:
        return []

    # --- what it pays ---------------------------------------------------------
    def rewards(self, node: dict) -> list:
        """Currency and Card items its panel lists, in the order shown."""
        return []

    def cards(self, node: dict) -> list:
        """Player cards the node shows or gives (their pictures are needed)."""
        return []

    # --- seasons ----------------------------------------------------------------
    def season(self, node: dict):
        """The season of the released data that describes the node, if it plays one."""
        return None

    def value(self, node: dict, key: str):
        """A setting of the node, or its field's default."""
        return node[key] if key in node else next(f.default for f in self.fields if f.key == key)

    def season_spec(self, node: dict):
        return None

    # --- playing --------------------------------------------------------------
    def start(self, placed, request):
        """The reply to starting the node's match (a matches.Request), or None."""
        return None

    def claim(self, placed):
        """The manager claims the node's reward."""

    def reset(self, node: dict):
        """Take back what the node gave, so that it can be won again."""
