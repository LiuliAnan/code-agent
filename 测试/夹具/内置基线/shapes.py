# 来源: py2many tests/cases/classes.py
# 情况: 类方法（ClassName.method，方法间相互调用）


class Foo:

    def bar(self):
        return self.baz()

    def baz(self) -> int:
        return 10
