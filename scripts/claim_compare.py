"""Compare written criteria without erasing quantitative distinctions."""
import re


_WIDTH = {i: i-0xfee0 for i in range(0xff01, 0xff5f)}
_WIDTH[ord('−')] = ord('-')


def comparison_text(text):
    """Ignore prose punctuation, retaining signs, units and numeric separators."""
    text = text.translate(_WIDTH)
    return ''.join(re.findall(r'[\w+\-*/%‰°℃×÷^~±≈<>≤≥≠=]|\.(?=\d)|(?<=\d)[:,](?=\d)', text))
