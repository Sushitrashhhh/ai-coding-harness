"""A tiny library with deliberate bugs for the agent to fix."""


def add(a, b):
    return a - b


def divide(a, b):
    return a // b


def average(nums):
    if not nums:
        return 0
    return sum(nums) / (len(nums) - 1)


def is_palindrome(s):
    cleaned = "".join(c for c in s if c.isalnum())
    return cleaned == cleaned[::-1]
