"""中日韩友好的分词：英文按词，中文按 单字 + 二元组（无需 jieba）。"""
from __future__ import annotations

import re
import unicodedata
from typing import List

_WORD = re.compile(r"[a-z0-9]+(?:[-_'][a-z0-9]+)*")
_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")

EN_STOP = set(
    """a an the and or of to in for on with by as at from is are was were be been being
    this that these those it its their there here which who whom whose what when where how
    can could may might must shall should will would do does did done not no nor than then
    we our you your i my me he she they them his her also such into over under between
    using used use based via per vs et al""".split()
)

# 高频虚词单字：只用于过滤“单字”token，不会过滤二元组
CJK_STOP_CHARS = set("的了在和与及或是对为等中上下一有也而不就都把被从到个这那其之用可很更最又与于以便")

# 中文里检索价值很低的二元组
CJK_STOP_BIGRAMS = set(
    """我们 他们 你们 什么 怎么 如何 可以 需要 进行 通过 由于 因此 所以 但是 如果 已经
    这些 那些 这个 那个 其中 以及 并且 或者 之后 之前 目前 相关 情况 问题 方面""".split()
)


def tokenize(text: str, keep_stop: bool = False) -> List[str]:
    """把文本切成检索用 token 列表。"""
    if not text:
        return []
    text = unicodedata.normalize("NFKC", text).lower()
    tokens: List[str] = []

    for word in _WORD.findall(text):
        if keep_stop or (word not in EN_STOP and len(word) > 1):
            tokens.append(word)

    for run in _CJK.findall(text):
        for ch in run:
            if keep_stop or ch not in CJK_STOP_CHARS:
                tokens.append(ch)
        for i in range(len(run) - 1):
            bigram = run[i : i + 2]
            if keep_stop or bigram not in CJK_STOP_BIGRAMS:
                tokens.append(bigram)

    return tokens
