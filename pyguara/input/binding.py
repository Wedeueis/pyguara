"""Key binding management."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pyguara.input.types import (
    BindingConflict,
    ConflictResolution,
    GamepadAxis,
    GamepadButton,
    InputContext,
    InputDevice,
    RebindResult,
)
from pyguara.log import get_logger

logger = get_logger(__name__)

BindingKey = tuple[InputDevice, int]
"""An input and its code: a key code, a button, or a `GamepadAxis` value."""

InputCode = int | GamepadButton | GamepadAxis
"""How a caller names a code. A gamepad's two are better named than numbered."""


def binding_key(device: InputDevice, code: InputCode) -> BindingKey:
    """Return the key an input is bound under.

    Args:
        device: The device. `GAMEPAD` also does for a `GamepadAxis`.
        code: Its key, button or axis.

    Raises:
        ValueError: If the device has no such thing as the code names.
    """
    if isinstance(code, GamepadAxis):
        if device not in (InputDevice.GAMEPAD, InputDevice.GAMEPAD_AXIS):
            raise ValueError(f"{device.name} has no {code}")
        return InputDevice.GAMEPAD_AXIS, code.value
    if isinstance(code, GamepadButton):
        if device is not InputDevice.GAMEPAD:
            raise ValueError(f"{device.name} has no {code}")
        return device, code.value
    return device, code


class KeyBindingManager:
    """Maps physical inputs (Device + Code) to Actions.

    Supports runtime rebinding, conflict detection, and serialization
    for persistence of user preferences.
    """

    # Current serialization format version
    BINDING_FORMAT_VERSION = 2

    def __init__(self, is_analog: Callable[[str], bool] | None = None) -> None:
        """Initialize the binding manager with default contexts.

        Args:
            is_analog: Whether an action is an analog one. Only bindings
                exported in format 1 need it: they did not tell a gamepad's
                axes from its buttons, and are read as buttons without it.
        """
        self._is_analog = is_analog
        # Map: Context -> BindingKey -> List[ActionName]
        self._bindings: dict[str, dict[BindingKey, list[str]]] = {}
        # Reverse map for quick action lookup: Context -> ActionName -> List[BindingKey]
        self._action_bindings: dict[str, dict[str, list[BindingKey]]] = {}

        for ctx in InputContext:
            self._bindings[ctx.value] = {}
            self._action_bindings[ctx.value] = {}

    def bind(
        self,
        device: InputDevice,
        code: InputCode,
        action: str,
        context: InputContext = InputContext.GAMEPLAY,
    ) -> None:
        """Bind a physical input to an action.

        Args:
            device: Input device type.
            code: Key/button code.
            action: Action name to bind.
            context: Input context for this binding.
        """
        ctx_name = context.value
        ctx_map = self._bindings.setdefault(ctx_name, {})
        key = binding_key(device, code)

        if key not in ctx_map:
            ctx_map[key] = []

        if action not in ctx_map[key]:
            ctx_map[key].append(action)

        # Update reverse mapping
        action_map = self._action_bindings.setdefault(ctx_name, {})
        if action not in action_map:
            action_map[action] = []
        if key not in action_map[action]:
            action_map[action].append(key)

    def get_actions(
        self, device: InputDevice, code: InputCode, context: InputContext
    ) -> list[str]:
        """Lookup actions for a specific device input.

        Args:
            device: Input device type.
            code: Key/button code.
            context: Input context to check.

        Returns:
            List of action names bound to this input.
        """
        key = binding_key(device, code)
        return self._bindings.get(context.value, {}).get(key, [])

    def get_bindings_for_action(
        self, action: str, context: InputContext
    ) -> list[BindingKey]:
        """Get all bindings for a specific action.

        Args:
            action: Action name to look up.
            context: Input context to check.

        Returns:
            List of binding keys for this action.
        """
        return self._action_bindings.get(context.value, {}).get(action, [])

    def unbind(
        self, action: str, context: InputContext, device: InputDevice | None = None
    ) -> None:
        """Remove an action's bindings, on every device or on one.

        Args:
            action: Action name to unbind.
            context: Input context to modify.
            device: Only remove the bindings on this device, or None for all.
        """
        ctx_name = context.value

        # Get bindings for this action
        bindings = [
            key
            for key in self._action_bindings.get(ctx_name, {}).get(action, [])
            if device is None or key[0] == device
        ]

        # Remove from primary bindings map
        ctx_bindings = self._bindings.get(ctx_name, {})
        for key in bindings:
            if key in ctx_bindings and action in ctx_bindings[key]:
                ctx_bindings[key].remove(action)
                if not ctx_bindings[key]:
                    del ctx_bindings[key]

        # Remove from reverse mapping
        remaining = [
            key
            for key in self._action_bindings.get(ctx_name, {}).get(action, [])
            if key not in bindings
        ]
        if remaining:
            self._action_bindings[ctx_name][action] = remaining
        elif ctx_name in self._action_bindings:
            self._action_bindings[ctx_name].pop(action, None)

        logger.debug(f"Unbound action '{action}' from context '{ctx_name}'")

    def unbind_key(
        self, device: InputDevice, code: InputCode, context: InputContext
    ) -> list[str]:
        """Remove all action bindings from a specific key.

        Args:
            device: Input device type.
            code: Key/button code.
            context: Input context to modify.

        Returns:
            List of actions that were unbound.
        """
        key = binding_key(device, code)
        ctx_name = context.value

        # Get actions bound to this key
        actions = self._bindings.get(ctx_name, {}).get(key, []).copy()

        # Remove from primary bindings
        if ctx_name in self._bindings and key in self._bindings[ctx_name]:
            del self._bindings[ctx_name][key]

        # Remove from reverse mapping
        for action in actions:
            if (
                ctx_name in self._action_bindings
                and action in self._action_bindings[ctx_name]
            ):
                if key in self._action_bindings[ctx_name][action]:
                    self._action_bindings[ctx_name][action].remove(key)

        return actions

    def get_conflicts(
        self, device: InputDevice, code: InputCode, context: InputContext
    ) -> list[str]:
        """Get actions already bound to a key.

        Args:
            device: Input device type.
            code: Key/button code.
            context: Input context to check.

        Returns:
            List of action names already bound to this key.
        """
        key = binding_key(device, code)
        return self._bindings.get(context.value, {}).get(key, []).copy()

    def rebind(
        self,
        action: str,
        new_device: InputDevice,
        new_code: InputCode,
        context: InputContext,
        resolution: ConflictResolution = ConflictResolution.ERROR,
        *,
        device_only: bool = False,
    ) -> tuple[RebindResult, BindingConflict | None]:
        """Rebind an action to a new key with conflict handling.

        Args:
            action: Action name to rebind.
            new_device: New input device type.
            new_code: New key/button code.
            context: Input context to modify.
            resolution: Strategy for handling conflicts.
            device_only: Replace only the action's bindings on `new_device`,
                keeping those on other devices, and swap only among them.

        Returns:
            Tuple of ``(result, conflict_info)``. ``conflict_info`` is ``None``
            when the new key was free. A ``SWAP`` on an action that had no prior
            binding has no key to trade back and returns ``UNBOUND``.

        Raises:
            ValueError: If resolution is ERROR and a conflict exists.
        """
        new_key = binding_key(new_device, new_code)
        new_device, new_code = new_key
        ctx_name = context.value

        # Check for conflicts
        conflicting_actions = self.get_conflicts(new_device, new_code, context)
        # Remove self from conflict list
        conflicting_actions = [a for a in conflicting_actions if a != action]

        conflict_info: BindingConflict | None = None
        if conflicting_actions:
            conflict_info = BindingConflict(
                key=new_key,
                existing_actions=conflicting_actions,
                context=context,
            )

        result = RebindResult.SUCCESS
        scope = new_device if device_only else None

        if conflicting_actions:
            if resolution == ConflictResolution.ERROR:
                raise ValueError(
                    f"Binding conflict: key {new_key} is already bound to "
                    f"{conflicting_actions} in context {ctx_name}"
                )
            elif resolution == ConflictResolution.SWAP:
                # Get current bindings for this action
                old_bindings = [
                    key
                    for key in self.get_bindings_for_action(action, context)
                    if scope is None or key[0] == scope
                ]

                # Unbind conflicting actions from new key
                self.unbind_key(new_device, new_code, context)

                # Unbind this action from old keys
                self.unbind(action, context, scope)

                # Bind this action to new key
                self.bind(new_device, new_code, action, context)

                # Bind conflicting actions to old keys
                for conf_action in conflicting_actions:
                    for old_key in old_bindings:
                        self.bind(old_key[0], old_key[1], conf_action, context)

                # A swap needs a key to swap *into*. When `action` had no prior
                # binding there is none, so the conflicting actions were just
                # unbound -- report that, not SWAPPED.
                result = RebindResult.SWAPPED if old_bindings else RebindResult.UNBOUND
            elif resolution == ConflictResolution.UNBIND:
                # Unbind conflicting actions
                self.unbind_key(new_device, new_code, context)

                # Unbind this action from old keys
                self.unbind(action, context, scope)

                # Bind to new key
                self.bind(new_device, new_code, action, context)

                result = RebindResult.UNBOUND
            elif resolution == ConflictResolution.ALLOW:
                # Unbind this action from old keys
                self.unbind(action, context, scope)

                # Allow multiple actions on same key
                self.bind(new_device, new_code, action, context)

                result = RebindResult.SUCCESS
        else:
            # No conflict, simple rebind
            self.unbind(action, context, scope)
            self.bind(new_device, new_code, action, context)

        logger.debug(
            f"Rebound action '{action}' to {new_key} in context '{ctx_name}': {result}"
        )
        return result, conflict_info

    def export_bindings(self) -> dict[str, Any]:
        """Export all bindings to a serializable dictionary.

        Returns:
            Dictionary suitable for JSON serialization.
        """
        data: dict[str, Any] = {
            "version": self.BINDING_FORMAT_VERSION,
            "bindings": {},
        }

        for ctx_name, ctx_bindings in self._bindings.items():
            ctx_data: dict[str, list[dict[str, Any]]] = {}

            for (device, code), actions in ctx_bindings.items():
                for action in actions:
                    if action not in ctx_data:
                        ctx_data[action] = []
                    ctx_data[action].append({"device": device.name, "code": code})

            if ctx_data:
                data["bindings"][ctx_name] = ctx_data

        return data

    def import_bindings(self, data: dict[str, Any]) -> None:
        """Import bindings from a dictionary, replacing current bindings.

        Args:
            data: Dictionary from export_bindings() or equivalent.

        Raises:
            ValueError: If data format is invalid or version unsupported.
        """
        version = data.get("version", 1)
        if version > self.BINDING_FORMAT_VERSION:
            raise ValueError(
                f"Unsupported binding format version: {version} "
                f"(max supported: {self.BINDING_FORMAT_VERSION})"
            )

        bindings_data = data.get("bindings", {})

        # Clear existing bindings
        for ctx in InputContext:
            self._bindings[ctx.value] = {}
            self._action_bindings[ctx.value] = {}

        # Import new bindings
        for ctx_name, ctx_data in bindings_data.items():
            try:
                context = InputContext(ctx_name)
            except ValueError:
                logger.warning(f"Unknown context '{ctx_name}' in imported bindings")
                continue

            for action, binding_list in ctx_data.items():
                for binding in binding_list:
                    try:
                        device = InputDevice[binding["device"]]
                        code = binding["code"]
                    except (KeyError, TypeError) as e:
                        logger.warning(
                            f"Invalid binding data for action '{action}': {e}"
                        )
                        continue
                    # A bool is an int, and a "32" would bind but never match
                    # a lookup, since keys compare by integer code.
                    if not isinstance(code, int) or isinstance(code, bool):
                        logger.warning(
                            f"Invalid binding data for action '{action}': "
                            f"code must be an integer, got {code!r}"
                        )
                        continue
                    if (
                        version < 2
                        and device is InputDevice.GAMEPAD
                        and self._is_analog is not None
                        and self._is_analog(action)
                    ):
                        device = InputDevice.GAMEPAD_AXIS
                    self.bind(device, code, action, context)

        logger.info("Imported key bindings")

    def reset_to_defaults(self) -> None:
        """Reset all bindings to empty state."""
        for ctx in InputContext:
            self._bindings[ctx.value] = {}
            self._action_bindings[ctx.value] = {}

        logger.info("Reset all key bindings")
