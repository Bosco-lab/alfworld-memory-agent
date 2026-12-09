"""Offline, instance-consistent task milestone completion from replayed facts.

The decomposition matches the frozen public Plan: find/take/[process]/finish.
No model memory, thought, verifier score, future observation or API is consulted.
This is a project-defined post-hoc metric, not ALFRED's native goal-condition rate.
"""
from __future__ import annotations
from dataclasses import dataclass
import re

VERSION = 'task-progress-facts-v1'
PROCESS = {'pick_clean_then_place_in_recep': ('clean', 'clean_objects'),
           'pick_heat_then_place_in_recep': ('heat', 'hot_objects'),
           'pick_cool_then_place_in_recep': ('cool', 'cool_objects')}
PLACE = 'pick_and_place_simple'
TWO = 'pick_two_obj_and_place'
LOOK = 'look_at_obj_in_light'
TASK_TYPES = frozenset((PLACE, TWO, LOOK, *PROCESS))
INSTANCE = re.compile(r'[a-z][a-z0-9_]* [1-9][0-9]*')
TAKE = re.compile(r'take ([a-z][a-z0-9_]* [1-9][0-9]*) from ([a-z][a-z0-9_]* [1-9][0-9]*)')
REQUIRED_TRUTH = {'held_objects', 'object_locations', 'at_receptacles',
                  'clean_objects', 'hot_objects', 'cool_objects', 'toggled_objects'}


def entity_type(name):
    return name.rsplit(' ', 1)[0] if isinstance(name, str) and INSTANCE.fullmatch(name) else None


@dataclass(frozen=True)
class ProgressSpec:
    task_type: str
    object_type: str
    receptacle_type: str | None = None
    lamp_type: str | None = None

    def __post_init__(self):
        if self.task_type not in TASK_TYPES:
            raise ValueError('Unsupported task family')
        for value in (self.object_type, self.receptacle_type, self.lamp_type):
            if value is not None and not re.fullmatch(r'[a-z][a-z0-9_]*', value):
                raise ValueError('Types must be exact lowercase names')
        if not self.object_type:
            raise ValueError('Missing target type')
        if self.task_type == LOOK:
            if self.lamp_type not in ('desklamp', 'floorlamp') or self.receptacle_type is not None:
                raise ValueError('Invalid light goal')
        elif self.receptacle_type is None or self.lamp_type is not None:
            raise ValueError('Invalid placement goal')

    @property
    def kinds(self):
        return ('find', 'take', PROCESS[self.task_type][0], 'place') if self.task_type in PROCESS else (
            'find', 'take', 'inspect_light' if self.task_type == LOOK else 'place')

    @property
    def denominator(self):
        return len(self.kinds) * (2 if self.task_type == TWO else 1)


def goal_expression(problem):
    """Parse only the actual PDDL :goal, excluding comments and initial facts."""
    clean = re.sub(r';[^\n]*', '', problem).lower()
    match = re.search(r'\(\s*:goal\b', clean)
    if not match:
        raise ValueError('Missing PDDL goal')
    tokens = re.findall(r'\(|\)|[^\s()]+', clean[match.start():])
    pos = 0

    def parse():
        nonlocal pos
        if pos >= len(tokens):
            raise ValueError('Incomplete PDDL goal')
        value = tokens[pos]; pos += 1
        if value == '(':
            node = []
            while pos < len(tokens) and tokens[pos] != ')':
                node.append(parse())
            if pos == len(tokens):
                raise ValueError('Unclosed PDDL goal')
            pos += 1
            return node
        if value == ')':
            raise ValueError('Unexpected PDDL closing bracket')
        return value
    return parse()


def expected_goal(spec):
    """Six exact PDDL templates from the pinned TextWorld games; fail closed."""
    obj = spec.object_type + 'type'
    dest = (spec.lamp_type if spec.task_type == LOOK else spec.receptacle_type) + 'type'
    if spec.task_type == LOOK:
        body = f'''(and
          (exists (?ot - object ?r - receptacle ?a - agent ?l - location)
            (and (objectType ?ot {dest}) (toggleable ?ot) (isToggled ?ot)
                 (receptacleAtLocation ?r ?l) (atLocation ?a ?l) (inReceptacle ?ot ?r)))
          (exists (?o - object ?a - agent) (and (objectType ?o {obj}) (holds ?a ?o))))'''
    elif spec.task_type == TWO:
        body = f'''(and (exists (?r - receptacle) (exists (?o1 - object)
          (and (objectType ?o1 {obj}) (receptacleType ?r {dest}) (inReceptacle ?o1 ?r)
            (exists (?o2 - object) (and (not (= ?o1 ?o2)) (objectType ?o2 {obj})
              (receptacleType ?r {dest}) (inReceptacle ?o2 ?r)))))))'''
    elif spec.task_type == PLACE:
        body = f'''(and (exists (?r - receptacle) (exists (?o - object)
          (and (inReceptacle ?o ?r) (objectType ?o {obj}) (receptacleType ?r {dest}))))))'''
    else:
        verb = PROCESS[spec.task_type][0]
        capability, state = {'clean': ('cleanable', 'isClean'), 'heat': ('heatable', 'isHot'),
                             'cool': ('coolable', 'isCool')}[verb]
        body = f'''(and (exists (?r - receptacle) (exists (?o - object)
          (and ({capability} ?o) (objectType ?o {obj}) (receptacleType ?r {dest})
               ({state} ?o) (inReceptacle ?o ?r))))))'''
    return goal_expression('(:goal ' + body + ')')


def validate_goal(spec, problem):
    actual = goal_expression(problem)
    if actual != expected_goal(spec):
        raise ValueError('Public task and supported pinned PDDL goal do not match')
    return actual


def _validate_truth(truth):
    if not isinstance(truth, dict) or not REQUIRED_TRUTH <= truth.keys():
        raise ValueError('Incomplete replay facts: unknown must not be scored as zero')


def _targets(spec, truth):
    names = set(truth['object_locations']) | set(truth['held_objects'])
    return sorted(name for name in names if entity_type(name) == spec.object_type)


def goal_satisfied(spec, truth):
    """Current goal truth, checked against the engine's won flag at every step.

Capability/type constraints have been checked by the exact pinned goal template.
Positive processing predicates can only be achieved by capable target objects.
"""
    _validate_truth(truth)
    targets = _targets(spec, truth)
    if spec.task_type == LOOK:
        held = any(obj in truth['held_objects'] for obj in targets)
        lamps = [name for name in truth['toggled_objects'] if entity_type(name) == spec.lamp_type]
        return held and any(set(truth['object_locations'].get(lamp, [])) & set(truth['at_receptacles']) for lamp in lamps)
    destinations = {rec for obj in targets for rec in truth['object_locations'].get(obj, [])
                    if entity_type(rec) == spec.receptacle_type}
    if spec.task_type == TWO:
        return any(sum(rec in truth['object_locations'].get(obj, []) for obj in targets) >= 2 for rec in destinations)
    return any(any(rec in truth['object_locations'].get(obj, []) for rec in destinations)
               and (spec.task_type not in PROCESS or obj in truth[PROCESS[spec.task_type][1]]) for obj in targets)


class ProgressTracker:
    """Consume only a verified prefix; score one consistent object assignment."""
    def __init__(self, spec, truth, feedback, admissible_commands):
        self.spec = spec
        self.seen = {}  # object -> earliest public positive evidence
        self.taken = {}  # object -> earliest successful physical pickup
        self.step = 0
        self._observe(truth, feedback, admissible_commands, 0)

    def _observe(self, truth, feedback, admissible_commands, step):
        _validate_truth(truth)
        targets = set(_targets(self.spec, truth))
        # Never read task text, proposed commands, hidden object locations or memory as discovery.
        public = feedback.split('Your task is to:', 1)[0].lower()
        listed = set()
        for listing in re.finditer(r'\byou see\s+([^.]*)', public):
            listed.update(INSTANCE.findall(listing.group(1)))
        for obj in sorted(listed & targets):
            self.seen.setdefault(obj, {'step': step, 'source': 'positive_public_listing'})
        for command in admissible_commands:
            match = TAKE.fullmatch(command)
            if match and match[1] in targets:
                self.seen.setdefault(match[1], {'step': step, 'source': 'public_admissible_take'})

    def advance(self, *, step, command, truth_before, truth_after, feedback,
                admissible_commands, is_invalid_action, matches_log=True):
        if matches_log is not True or step != self.step + 1:
            raise ValueError('Only consecutive, verified replay steps may be scored')
        _validate_truth(truth_before); _validate_truth(truth_after)
        self._observe(truth_after, feedback, admissible_commands, step)
        match = TAKE.fullmatch(command)
        if not is_invalid_action and match and entity_type(match[1]) == self.spec.object_type:
            obj = match[1]
            if obj not in truth_before['held_objects'] and obj in truth_after['held_objects']:
                self.taken.setdefault(obj, {'step': step, 'source': 'verified_pickup_transition'})
                self.seen.setdefault(obj, {'step': step, 'source': 'verified_pickup_transition'})
        self.step = step
        return self.snapshot(truth_after)

    def snapshot(self, truth):
        _validate_truth(truth)
        objects = _targets(self.spec, truth)
        destinations = sorted({rec for obj in objects for rec in truth['object_locations'].get(obj, [])
                               if entity_type(rec) == self.spec.receptacle_type}) or [None]
        if self.spec.task_type != TWO:
            destinations = [None]
        candidates = []
        for destination in destinations:
            per_object = []
            for obj in objects:
                milestones = {'find': obj in self.seen, 'take': obj in self.taken}
                if self.spec.task_type in PROCESS:
                    verb, state_key = PROCESS[self.spec.task_type]
                    milestones[verb] = obj in self.taken and obj in truth[state_key]
                if self.spec.task_type == LOOK:
                    lit_here = any(entity_type(lamp) == self.spec.lamp_type and
                                   set(truth['object_locations'].get(lamp, [])) & set(truth['at_receptacles'])
                                   for lamp in truth['toggled_objects'])
                    milestones['inspect_light'] = obj in truth['held_objects'] and bool(lit_here)
                else:
                    placements = [rec for rec in truth['object_locations'].get(obj, [])
                                  if entity_type(rec) == self.spec.receptacle_type]
                    milestones['place'] = obj in self.taken and bool(
                        destination in placements if self.spec.task_type == TWO else placements)
                per_object.append({'object': obj, 'milestones': milestones,
                                   'completed': sum(milestones.values()),
                                   'first_seen': self.seen.get(obj), 'first_taken': self.taken.get(obj)})
            # Sort on score, then name; no rule or memory preference affects assignment.
            per_object.sort(key=lambda row: (-row['completed'], row['object']))
            assignment = per_object[:2 if self.spec.task_type == TWO else 1]
            candidates.append({'assignment': assignment, 'destination': destination,
                               'completed': sum(row['completed'] for row in assignment)})
        chosen = min(candidates, key=lambda row: (-row['completed'], row['destination'] or '',
                                                tuple(x['object'] for x in row['assignment'])))
        numerator, denominator = chosen['completed'], self.spec.denominator
        return {'step': self.step, 'numerator': numerator, 'denominator': denominator,
                'progress_rate': numerator / denominator, 'goal_satisfied': goal_satisfied(self.spec, truth),
                'assignment': chosen['assignment'], 'destination': chosen['destination']}
