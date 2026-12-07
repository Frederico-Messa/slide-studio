from __future__ import annotations


def exact_replace(original: str, find: str, replacement: str, replace_all: bool, description: str) -> str:
    if not isinstance(find, str) or not find or len(find) > 8_000_000 or not isinstance(replacement, str):
        raise ValueError('An exact replacement requires nonempty find text and replacement text')
    if type(replace_all) is not bool:
        raise ValueError('all must be a boolean')
    count = original.count(find)
    if count == 0:
        raise ValueError(f'Exact text not found in {description}: {find[:120]!r}')
    if count != 1 and not replace_all:
        raise ValueError(f'Exact text appears {count} times in {description}; choose a narrower target or use all=true')
    if find == replacement:
        raise ValueError(f'Edit does not change {description}')
    return original.replace(find, replacement, -1 if replace_all else 1)
