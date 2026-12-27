# When oo-ratchet gives good advice

Notes from clearing `src/punt_vox/core`, then the small classes of
`src/punt_vox/daemon`, `src/punt_vox/daemon/voice_call` and
`src/punt_vox/daemon/workers`, with oo-ratchet, judged against the
[code smells of Beck and Fowler](https://edinburgh-napier.github.io/SET09102/notes/unit1_code_quality/code_smells.html).
That page makes the point these notes rest on: a smell does not always indicate
a problem.

The rule that came out of it is PY-OO-8 in
[`python-oo-design-requirements.md`](../../.claude/rules/python-oo-design-requirements.md).

## Result

`core` was scored with oo-ratchet `9755703a`, before and after.

| Finding | Gated | Before | After |
|---------|-------|-------:|------:|
| `misplaced-class` | yes | 5 | 0 |
| `hollow-class` | yes | 4 | 0 |
| `stateless-function-bag` | no | 3 | 1 |
| `feature-envy` | no | 1 | 0 |
| `global-state` | no | 1 | 0 |
| `envied-data` | no | 2 | 1 |
| `data-clump` | no | 8 | 8 |
| `primitive-params` | no | 16 | 16 |
| Total | | 40 | 26 |

`core` also has no `oo` gap left. It keeps 2 coupling gaps, both on one enum, and
3 suppressions. The remaining findings were read one by one and left on purpose;
the reasons are below.

## Good advice

**`hollow-class` (lazy element).** Right 4 times out of 4. Each class was built,
called once and dropped: `SessionId(value).require(where)` became
`require_session_id(value, where)`. The code got shorter and tests lost a
construction step. The rule's own exemption, that a rewrite must not need more
than 4 parameters, kept it from suggesting a worse signature.

**`misplaced-class` (shotgun surgery, lazy element).** Right 4 times, neutral
once. Git history is the check that settles it: do the two files change in the
same commits?

| Class | Commits that also changed its user | Verdict |
|-------|-----------------------------------|---------|
| `ConfigLock` | 2 of 2 | move |
| `LockSite` | 2 of 2 | move |
| `RepoConfigTarget` | 4 of 5 | cleared by absorbing `InheritedConfig` |
| `InheritedConfig` | 4 of 8 | move |
| `ConfigFile` | 3 of 4 | neutral: the merged file is long |

`daemon/workers` had 14 more, and 12 moved. 11 of those had changed only in
commits that also changed their user; `HookReports` had in 1 of 2. `BrokerReaper`
and `ClaudeTrust` stayed: each was cleared by absorbing its own helper. No merged
file passes 400 lines of code. `branch_status.py` is the longest by the other
count, at 495 lines with comments. The moved classes are listed in
`__all__`, because their own tests import them.

**`feature-envy`.** Right once out of once. A function read three fields of a
session view to decide whether a reminder matters. It is now a property of the
view.

**`global-state`.** Right once out of once. A module dictionary filled by a class
method now belongs to that class.

**`stateless-function-bag`.** Right 2 times out of 3. `MusicDirectory` and
`SeedNotices` were namespaces for functions. The third is under "Leave it".

**`public_names`.** Right. A package re-exported three names nobody imported from
it.

**`complexity_excess`.** Right. Four functions in the config store had nested
conditions that read straight through once flattened.

**Suppression count.** Right, and it found a flaw in our rules. Two exception
classes needed a type-checker suppression only because we require `__new__`.
As dataclasses they need none.

## Leave it

**LCOM on an enum.** Wrong. `types/programs/format.py` is an enum with two
independent lookups, `label` and `pool_size`. LCOM counts pairs of methods that
share no field, so two one-line lookups score 1.0, the worst value. Neither
lookup can be merged or moved to improve anything. An enum member is its own
state.

**`data-clump` on the class that cures it.** Wrong. `VoiceTuning` holds
stability, similarity, style and speaker boost. It was extracted so callers
stop passing the four apart, and it is still reported, because the flat MCP
arguments and the command-line options that feed it carry the same names. The
finding should name the places that spread the fields out, not the class that
gathers them.

**`data-clump` across a boundary.** Weak. `SynthesisSpec` and `AudioRequest` share
voice, language, rate and vibe tags. One is what a caller may leave unset, the
other is what a provider is told after defaults are filled. They convert in one
place. Sharing a type would tie the wire to the provider interface. The same
holds for `id`, `name`, `style` and `vibe` on three catalog messages.

**`primitive-params`.** Weak: 16 findings, no useful one. The threshold is two
primitives, so it reports `read_field(name, default)`, `parse(text, where)` and
`output(args, strict=...)`. Primitive obsession is a primitive that carries a
rule checked in several places. A key with its value is not that, and wrapping
one adds a class with no behavior: the lazy element `hollow-class` then removes.

**`envied-data` on a message.** Right once, wrong once. The reader of `HostRule`
joined two of its fields to list the files vox owns; that step is now a method
of `HostRule`. `TrackRequest` is a prompt and a length, built by the music
producer and read by the provider. A message exists to be read.

**`stateless-function-bag` passed as a value.** `EnablementState` is handed to
other code as an object that satisfies a protocol. Loose functions would need a
new holder at that call. The exemption for this case covers only the outer
layers.

**Suppressions at an SDK boundary.** Three stay: loading `boto3` late, because the
command line imports the module and `boto3` is slow to load; catching any error
the AWS SDK raises while looking for credentials; and running git from a path
chosen at run time.

**`misplaced-class` beside a module already over the size target.** Wrong for
now. `DeviceWatch` and `StreamRelease` are used only by `PcmStreamSink`, and git
shows they change together. Their user's file is 447 lines, so moving them in
would make it 628. Shorten `pcm_stream.py` first, then move them.

`SessionNotes` is the same case: it is 307 lines, and `SessionBlock`, its only
user, would grow from 92 lines to about 390.

**`hollow-class` on a value checked early.** Wrong. `TextSplitter` refuses a
character limit below 1 when it is built, and `ChunkedSynthesis` keeps it for
its lifetime. As `split_text(text, max_chars)` a bad limit is accepted at
construction and fails only at the first request.

## Where the tool works against itself

1. **Split and merge pull in opposite directions.** `module_size` asks for a
   split of a long file. `misplaced-class` then refuses the class that was split
   out, because it has one user. `ConfigFile` sits on that line.
2. **Two measures of size.** `misplaced-class` compares lines of code without
   comments. Our rule and most readers count all lines. `frontmatter.py` is
   168 by one count and 382 by the other.
3. **Shape metrics made some of this debt.** `method_ratio`,
   `class_to_func_ratio` and `classes_per_module` rewarded wrapping functions in
   classes and one class per file. Version `9755703a` no longer gates them. Our
   rules still asked for the same thing, and six modules cited the
   class-per-module limit as their reason to exist or stay apart.
4. **Advisory counts look like a to-do list.** The goal output says to fix every
   allowed gap and lower the allowance. For `primitive-params` that instruction
   does harm.

## Suggestions for oo-ratchet

1. Skip LCOM for enums, and for frozen value types whose methods only read
   `self`.
2. Do not report `data-clump` on a class whose fields are the clump. Report the
   signatures that repeat them.
3. Raise `primitive-params` to three primitives, ignore keyword-only booleans,
   and ignore a parameter paired with its default. Better, report only a
   primitive validated in more than one place.
4. In `misplaced-class`, show how often the two files changed together. It is the
   best evidence for the move, and git already has it.
5. Exempt a class split from a module over the size target from the
   one-user refusal.
6. Apply the "used as a value" exemption of `stateless-function-bag` in every
   layer.
7. Print the smell name with each finding, and a line on when to leave it.
8. Let a repository record a finding as reviewed, with a reason. Today an
   allowance is only a number, so a judged finding and a neglected one look the
   same.

## Refactoring with rope

[Rope](https://github.com/python-rope/rope) was tried on a copy of the code by
repeating the `LockSite` move.

- **Rename is dependable for code.** Renaming `ConfigStore.write_fields` found
  every use in 23 files, and did not touch the method of the same name on
  another class, which text search confuses. It does not see names inside
  strings, such as a patched attribute or code run in a subprocess. Search for
  those separately.
- **Move needs repair.** It updated the caller in the tests, but the new module
  imported the class back from the module it had just left, so importing it
  failed. It also ignored `TYPE_CHECKING` blocks and left the empty module
  behind.
- **Use it to find and rename**, then run the type checkers and the tests. Do not
  commit its output of a move unread.
