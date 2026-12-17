from unittest import mock

from django.test import TestCase

from bluebottle.fsm.effects import Effect, RelatedTransitionEffect, TransitionEffect
from bluebottle.fsm.state import TransitionNotPossible
from bluebottle.fsm.triggers import Trigger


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

    def post_save_effect(self, conditions):
        transition = mock.Mock()
        machine = mock.Mock()
        machine.possible_transitions.return_value = [transition]

        instance = mock.Mock()
        instance.states = machine
        instance._postponed_effects = []

        effect_class = TransitionEffect(transition, conditions=conditions, post_save=True)
        return transition, machine, instance, effect_class

    def test_post_save_transition_effect_waits_for_save(self):
        full = []
        transition, machine, instance, effect_class = self.post_save_effect([lambda effect: bool(full)])

        Trigger(effects=[effect_class]).execute(instance, [])

        transition.execute.assert_not_called()
        self.assertEqual(len(instance._postponed_effects), 1)

        full.append(True)
        instance._postponed_effects[0].post_save()

        transition.execute.assert_called_once_with(machine)
        instance.save.assert_called_once_with()

    def test_post_save_transition_effect_checks_conditions_after_save(self):
        transition, machine, instance, effect_class = self.post_save_effect([lambda effect: False])

        Trigger(effects=[effect_class]).execute(instance, [])
        instance._postponed_effects[0].post_save()

        transition.execute.assert_not_called()
        instance.save.assert_not_called()

    def test_related_transition_effect_checks_related_conditions_per_instance(self):
        transition = mock.Mock()

        def related(full):
            instance = mock.Mock()
            instance.full = full
            instance.states.possible_transitions.return_value = [transition]
            instance.states.transitions = {'transition': transition}
            return instance

        full = related(True)
        not_full = related(False)

        parent = mock.Mock()
        parent.children = [full, not_full]

        effect = RelatedTransitionEffect(
            'children', transition, related_conditions=[lambda effect: effect.instance.full]
        )(parent)
        effect.pre_save(effects=[])
        effect.post_save()

        full.save.assert_called_once_with()
        not_full.save.assert_not_called()
