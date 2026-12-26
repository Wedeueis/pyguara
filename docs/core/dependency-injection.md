# Dependency Injection

`pyguara.di` is a reflection-based container. Services are registered against
an interface type and constructed by reading their constructor's type hints —
no attributes, no registration DSL.

```python
container = DIContainer()
container.register_singleton(IPhysicsEngine, RapierEngine)
container.register_transient(IProjectile, Bullet)

engine = container.get(IPhysicsEngine)
```

Anything the constructor annotates is resolved recursively:

```python
class PhysicsSystem:
    def __init__(self, engine: IPhysicsEngine, dispatcher: EventDispatcher) -> None:
        ...

container.get(PhysicsSystem)   # both arguments injected
```

## Lifetimes

| Lifetime | Instances | Use for |
| --- | --- | --- |
| `SINGLETON` | One per container | Engine services: renderer, physics, audio |
| `SCOPED` | One per `DIScope` | Per-scene or per-request resources |
| `TRANSIENT` | One per request | Stateless helpers, short-lived objects |

```python
container.register_singleton(IRenderer, PygameBackend)
container.register_scoped(ILevelCache, LevelCache)
container.register_transient(IPathfinder, AStarPathfinder)
container.register_instance(IConfig, loaded_config)   # pre-built object
container.register_factory(ISaves, open_saves)        # built by a function
```

`register_factory()` takes a function for what a constructor cannot say by
itself: a choice between two implementations, or an argument that is no
service. Its annotated parameters are injected like a constructor's. It is
called once, when the service is first asked for, unless given another
lifetime.

`register_instance()` validates the object against the interface when that
interface is a `@runtime_checkable` Protocol — the only registration that can
check anything up front, since the others have a class and no instance yet. A
Protocol without the decorator cannot be checked at runtime, and is taken as is.

Re-registering a type replaces it, **including any singleton already handed
out**. A later `get()` returns the new implementation.

### Lifetimes must not be captured downwards

A singleton may depend on singletons and transients. It may **not** depend on
a scoped service:

```python
container.register_scoped(ILevelCache, LevelCache)
container.register_singleton(IWorld, World)   # World(cache: ILevelCache)

with container.create_scope() as scope:
    scope.get(IWorld)     # DIException
```

This is the captive-dependency problem. The singleton outlives the scope, so
it would keep holding a `LevelCache` the scope had already disposed. Singletons
are therefore always constructed **without** a scope, and the attempt fails
loudly rather than producing an object that silently rots.

The safe directions:

| Consumer | May depend on |
| --- | --- |
| Singleton | Singleton, Transient |
| Scoped | Singleton, Scoped, Transient |
| Transient | Singleton, Scoped, Transient |

## Scopes

A scope owns one instance of each scoped service and disposes them when it
closes. Always use it as a context manager:

```python
with container.create_scope() as scope:
    cache = scope.get(ILevelCache)
    assert scope.get(ILevelCache) is cache
# scope disposed
```

On disposal, each scoped instance is torn down newest-first via `dispose()`,
or `close()` if it has no `dispose()`. A teardown that raises is **logged and
skipped**, so one broken object cannot strand the rest.

A disposed scope refuses to resolve — anything created afterwards would never
be cleaned up:

```python
scope.dispose()
scope.get(ILevelCache)     # DIException
```

### A scope for each scene, and one for a run

Every scene has a scope of its own, `self.scope`, made before `on_enter()` and
disposed after it exits. For what must outlast a change of scene but not the
game, such as a roguelike run, open a run scope:

```python
self.container.begin_run_scope()                    # a run starts
stream = self.container.run_scope.get(RunStream)    # in any scene of the run
self.container.end_run_scope()                      # it ends
```

Beginning another disposes the last, and `run_scope` is `None` outside a run.

## Optional dependencies

`Optional[X]` and `X | None` resolve to `X`. A wider union takes its first
non-`None` member.

A dependency that is not registered raises `ServiceNotFoundException` — unless
the parameter declares a default, in which case it is skipped and Python
supplies the default:

```python
class Renderer:
    def __init__(self, profiler: IProfiler | None = None) -> None:
        ...   # profiler is None when IProfiler was never registered
```

`*args` and `**kwargs` are never injection points and are skipped entirely.

## Cycle detection

A dependency cycle raises `CircularDependencyException` naming the chain:

```
Circular dependency detected: ServiceA -> ServiceB -> ServiceA
```

Detection state is **thread-local**, so a resolution on one thread never sees
another's partial chain.

## Threading

Registration and resolution are guarded by a reentrant lock, so a singleton is
constructed at most once even under contention, and resolving through a
`DIScope` takes the same lock as resolving through the container.

A scope disposes its services **without** the lock, so a `dispose()` may wait
for a thread that is still using the container. A service that another thread was
building when its scope closed is never handed out half alive: the resolution is
either finished before the scope closes, or refused.

The lock is held for the whole resolution, constructors included, so a slow
constructor blocks other threads for its duration. Build the container during
bootstrap rather than resolving on hot paths from several threads.

## Decorators

Classes may carry their own registration metadata:

```python
@singleton(IPhysicsEngine)
class RapierEngine: ...

@scoped(ILevelCache)
class LevelCache: ...

auto_register(container, RapierEngine, LevelCache)
```

## Error strategy

Controls what happens when the container cannot read a constructor's hints —
an unresolvable forward reference, say:

| Strategy | Behaviour |
| --- | --- |
| `RAISE` *(default)* | Log, then raise `DIException`. Fail fast. |
| `LOG` | Log and register with no dependencies. |
| `IGNORE` | Register with no dependencies, silently. |

## From a scene, and from outside

A scene does not call `container.get` for the common services: it has
`self.scene_manager`, `self.ui_manager`, `self.input_manager` and
`self.application` (see [Scenes](scenes.md)). `self.container.get(T)` is the
escape hatch for the rest. Outside a scene, `app.container` is the public way
in; nothing should read `app._container`. ADR 0012 records the decision.

## Rules of thumb

1. Register everything during bootstrap; resolve, don't re-register, later.
2. Singletons never depend on scoped services. Push shared state up, or make
   the consumer scoped too.
3. Scopes belong in `with` blocks.
4. Annotate constructors. An unannotated parameter is invisible to injection.
5. Give a parameter a default when the dependency is genuinely optional; that
   is the only thing that makes a missing registration non-fatal.
