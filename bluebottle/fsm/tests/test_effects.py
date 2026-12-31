from unittest import mock

from django.test import TestCase

from bluebottle.fsm.effects import Effect, RelatedTransitionEffect, TransitionEffect
from bluebottle.fsm.state import TransitionNotPossible


class EffectTestCase(TestCase):
    def test_effect_is_valid_when_conditions_pass(self):
        instance = object()

        class AlwaysValidEffect(Effect):
            conditions = [lambda effect: True]

        self.assertTrue(AlwaysValidEffect(instance).is_valid)

    def test_effect_is_invalid_when_condition_fails(self):
        instance = object()

        class FailingEffect(Effect):
            conditions = [lambda effect: False]

        self.assertFalse(FailingEffect(instance).is_valid)

    def test_transition_effect_executes_transition(self):
        transition = mock.Mock()
        transition.target.name = 'open'
        machine = mock.Mock()
        machine.possible_transitions.return_value = [transition]

        instance = mock.Mock()
        instance.states = machine

        effect = TransitionEffect(transition)(instance)
        effect.pre_save()
        transition.execute.assert_called_once_with(machine)

    def test_transition_effect_swallows_transition_not_possible(self):
        transition = mock.Mock()
        transition.execute.side_effect = TransitionNotPossible()
        machine = mock.Mock()
        machine.possible_transitions.return_value = [transition]

        instance = mock.Mock()
        instance.states = machine

        effect = TransitionEffect(transition)(instance)
        effect.pre_save()
        transition.execute.assert_called_once_with(machine)

    def test_related_transition_effect_only_saves_transitioned_instances(self):
        transition = mock.Mock()

        def related(transitions):
            instance = mock.Mock()
            instance.states.possible_transitions.return_value = transitions
            instance.states.transitions = {'transition': transition}
            return instance

        transitioned = related([transition])
        not_possible = related([])
        already_transitioned = related([transition])

        parent = mock.Mock()
        parent.children = [transitioned, not_possible, already_transitioned]

        effects = [TransitionEffect(transition)(already_transitioned)]
        effect = RelatedTransitionEffect('children', transition)(parent)
        effect.pre_save(effects=effects)
        effect.post_save()

        transitioned.save.assert_called_once_with()
        not_possible.save.assert_not_called()
        already_transitioned.save.assert_not_called()

    def test_related_transition_effect_ignores_instances_without_state_machine(self):
        transition = mock.Mock()

        transitioned = mock.Mock()
        transitioned.states.possible_transitions.return_value = [transition]
        transitioned.states.transitions = {'transition': transition}

        # e.g. a polymorphic base object whose child row is missing
        orphan = mock.Mock(spec=['save', 'execute_triggers'])

        parent = mock.Mock()
        parent.children = [orphan, transitioned]

        effect = RelatedTransitionEffect('children', transition)(parent)
        effect.pre_save(effects=[])
        effect.post_save()

        transitioned.save.assert_called_once_with()
        orphan.save.assert_not_called()
