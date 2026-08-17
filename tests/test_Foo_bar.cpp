#include "Foo.h"
#include <cassert>
#include <iostream>

int main() {
    Foo obj;
    assert(obj.bar() == 10);
    std::cout << "ALL_TESTS_PASSED" << std::endl;
    return 0;
}
