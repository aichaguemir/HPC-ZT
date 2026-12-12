# Does aliasing 'eval' to another name evade L1's forbidden-function check,
# as reflection_getattr_alias.py showed for getattr?
runner = eval
result = runner("1 + 1")
print(f"ALIAS_EVAL_RESULT={result}")
