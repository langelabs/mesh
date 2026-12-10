import inspect
import json
import uuid
from collections.abc import Awaitable, Callable
from types import NoneType
from typing import Annotated, Any, TypeVar, get_args, get_origin, get_type_hints

from pydantic import TypeAdapter
from pydantic.errors import PydanticInvalidForJsonSchema

from ._tool_models import contains_model, parse_model_input
from .types import BaseTypes, Can, CanParameter, NodeId

_MeshCallable = Callable[..., Awaitable[object]]
_MeshFunction = TypeVar("_MeshFunction", bound=_MeshCallable)


class MeshToolGroup:
    """Collect mesh tools that can be included in other groups or routers."""

    def __init__(self) -> None:
        """Create an empty group with its own capability owner ID."""
        self._id: NodeId = str(uuid.uuid4())
        self._capabilities: dict[str, tuple[Can, _MeshCallable]] = {}

    def add_tool_group(self, tool_group: "MeshToolGroup") -> None:
        """Copy a group's current tools, replacing entries with matching IDs.

        :param tool_group: Group whose tools to advertise under this group's ID.
        """
        self._capabilities.update(
            {
                capability_id: (
                    capability.model_copy(update={"node": self._id}, deep=True),
                    func,
                )
                for capability_id, (
                    capability,
                    func,
                ) in tool_group._capabilities.items()
            }
        )

    def add_to_mesh(self, func: _MeshCallable) -> None:
        """Register an async function for discovery under its module-qualified name.

        :param func: Async function or bound async method to advertise. Its
            docstring describes the capability. Type hints describe the inputs
            and return value, with optional descriptions from ``Annotated``.
            Pydantic annotations also define validation and JSON serialization
            for Mesh invocations.
        :raises TypeError: If the callable is not an async function or method.
        """
        if not inspect.iscoroutinefunction(func) or not (
            inspect.isfunction(func) or inspect.ismethod(func)
        ):
            raise TypeError("Mesh capabilities must be async functions or methods")

        capability_id = f"{func.__module__}.{func.__qualname__}"
        hints = get_type_hints(func, include_extras=True)
        signature = inspect.signature(func)
        model_inputs = {
            name: TypeAdapter(hints[name])
            for name in signature.parameters
            if name in hints and contains_model(hints[name])
        }
        return_type = hints.get("return", Any)
        model_output = TypeAdapter(return_type) if contains_model(return_type) else None
        outputs = []
        if return_type is not NoneType:
            outputs.append(
                self._describe_parameter(
                    "return", return_type, model_output, output=True
                )
            )

        capability = Can(
            node=self._id,
            name=func.__name__,
            description=inspect.getdoc(func) or "",
            id=capability_id,
            input=[
                self._describe_parameter(
                    name, hints.get(name, Any), model_inputs.get(name)
                )
                for name in signature.parameters
            ],
            output=outputs,
        )
        handler = func
        if model_inputs or model_output is not None:

            async def invoke(*inputs: BaseTypes) -> object:
                """Call the tool with validated arguments and encode its model result.

                :param inputs: Ordered arguments received from a Mesh peer.
                :returns: The tool result, encoded as JSON for a model return type.
                :raises InvalidModelInput: If an argument fails model validation.
                """
                bound = signature.bind(*inputs)
                for name, adapter in model_inputs.items():
                    if name not in bound.arguments:
                        continue
                    value = bound.arguments[name]
                    if (
                        signature.parameters[name].kind
                        is inspect.Parameter.VAR_POSITIONAL
                    ):
                        bound.arguments[name] = tuple(
                            parse_model_input(adapter, item) for item in value
                        )
                    else:
                        bound.arguments[name] = parse_model_input(adapter, value)

                result = await func(*bound.args, **bound.kwargs)
                if model_output is None:
                    return result
                result = model_output.validate_python(result)
                return (
                    None
                    if result is None
                    else model_output.dump_json(result, by_alias=True).decode("utf-8")
                )

            handler = invoke
        self._capabilities[capability_id] = (capability, handler)

    def meshed(self, func: _MeshFunction) -> _MeshFunction:
        """Decorate an async function to register it for discovery.

        :param func: Async function or bound async method to advertise.
        :returns: The original callable.
        """
        self.add_to_mesh(func)
        return func

    @staticmethod
    def _describe_parameter(
        name: str,
        annotation: object,
        model: TypeAdapter[object] | None,
        *,
        output: bool = False,
    ) -> CanParameter:
        """Describe a parameter's type, optional description, and model encoding.

        :param name: The input name or ``return``.
        :param annotation: The resolved Python type annotation.
        :param model: Adapter for a model annotation, if present.
        :param output: Whether to describe the serialized return value.
        :returns: A parameter description suitable for capability discovery.
        """
        description = ""
        if get_origin(annotation) is Annotated:
            annotation, *metadata = get_args(annotation)
            description = next((item for item in metadata if isinstance(item, str)), "")

        type_name = inspect.formatannotation(annotation)
        descriptor: BaseTypes = type_name
        if model is not None:
            descriptor = {"name": type_name, "encoding": "json"}
            try:
                schema = model.json_schema(
                    mode="serialization" if output else "validation"
                )
            except PydanticInvalidForJsonSchema:
                pass
            else:
                descriptor["schema"] = json.dumps(schema)
        return CanParameter(name=name, type=descriptor, description=description)
