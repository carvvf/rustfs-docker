# Native patches

Each `<component>/NNNN-name.patch` is a reviewed change to the verified upstream
source of `rustfs` or `rc`, applied in name order before compilation. See
[native patches](../docs/native-patches.md) for the policy and the record of
every carried patch. Patches must not change dependencies and are removed once
the selected upstream release contains them.
