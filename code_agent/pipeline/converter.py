"""阶段 5：逐函数 C++ 转换编排器。

核心转换循环（每个函数）：
    生成 -> 编译 -> (数值测试) -> 审查 -> (失败则修复，最多 N 次)

按分类策略区分处理：
    - llm_generated / cpp_builtin + 有追踪 -> 完整数值测试
    - cpp_library -> 仅编译检查（需外部库，可能编译失败）
    - stub -> 仅编译检查

按调用图拓扑排序处理（被依赖的函数先转换），这样测试调用方时
被调用方的 .cpp 已存在，可以一起编译链接。

关键修复（2026-08-11）：
    - 测试期望值冻结：由 test_builder 确定性构造（golden-run oracle），
      repair / review 修复循环一律不重写 test_source（消除 test oracle paradox）
    - 审查门：review 拒绝时以审查意见强制修复并重新验证（有界），不再只是记录
    - 类方法按"类单元"转换（py2many 式）：一次生成整个类（Foo.h/Foo.cpp），
      方法间 this-> 互调可解析，产出与集成命名对齐

不使用 LangChain。组合 CodeGenerator（LLM）+ cpp_tester（确定性）。
"""

import os
import time

from code_agent.models.classification import (
    ClassificationReport,
    ClassificationResult,
    FuncCategory,
)
from code_agent.models.conversion import (
    ConversionReport,
    ConversionStatus,
    CppFunction,
    TestResult,
)
from code_agent.models.function import FuncSymbol
from code_agent.models.project import ProjectGraph
from code_agent.models.trace import TraceLog
from code_agent.pipeline.code_generator import CodeGenerator
from code_agent.pipeline.cpp_tester import compile_cpp, make_temp_dir, run_test
from code_agent.pipeline.test_builder import build_test_source, sample_test_cases
from code_agent.pipeline.timeouts import STEP_BUDGET, log


class Converter:
    """逐函数 C++ 转换编排器。"""

    def __init__(
        self,
        generator: CodeGenerator | None = None,
        max_attempts: int = 3,
    ) -> None:
        self._generator = generator or CodeGenerator()
        self._max_attempts = max_attempts

    # ------------------------------------------------------------------
    # 公开 API
    # ------------------------------------------------------------------

    def convert_project(
        self,
        graph: ProjectGraph,
        classification: ClassificationReport,
        trace_log: TraceLog | None = None,
        output_dir: str = "cpp_output",
    ) -> ConversionReport:
        """转换整个项目所有函数。

        类方法（Foo.bar）按类聚合为"类单元"一次转换，产出 Foo.h/Foo.cpp。
        """
        os.makedirs(output_dir, exist_ok=True)
        os.makedirs(os.path.join(output_dir, "tests"), exist_ok=True)
        report = ConversionReport(functions={}, output_dir=output_dir)

        # 拓扑排序：被依赖的函数先处理
        order = self._topo_sort(graph)
        converted: set[str] = set()          # 已转换的函数名
        converted_classes: set[str] = set()  # 已转换的类名
        # 已转换依赖的真实 C++ 声明（函数名 -> 声明行），供调用方精确调用
        converted_decls: dict[str, str] = {}

        for name in order:
            if name not in graph.functions:
                continue
            func = graph.functions[name]
            result = classification.results.get(name)
            if result is None:
                # 没有分类结果，默认 llm_generated
                result = ClassificationResult(
                    function_name=name,
                    category=FuncCategory.LLM_GENERATED,
                )

            # 类方法：按类聚合，整个类一次转换
            if "." in name:
                cls = self._class_base(name)
                if cls in converted_classes:
                    converted.update(m.name for m in graph.functions.values()
                                     if self._class_base(m.name) == cls)
                    continue
                # 收集该类的所有方法
                methods = sorted(
                    (graph.functions[n] for n in graph.functions
                     if self._class_base(n) == cls),
                    key=lambda m: m.name,
                )
                # 外部依赖（类方法调用的项目内非本类函数）须已转换
                ext_deps = {
                    c for m in methods for c in m.calls
                    if c in graph.functions and self._class_base(c) != cls
                }
                if ext_deps and not ext_deps.issubset(converted):
                    # 拓扑序保证依赖先于本类被访问，这里只可能是依赖转换失败。
                    # 记录 failed 而非静默跳过（修复 R3：否则整个类从 report 消失，
                    # 失败原因不可见）。
                    failed_deps = sorted(ext_deps - converted)
                    converted_classes.add(cls)
                    for m in methods:
                        res = classification.results.get(m.name)
                        cpp = CppFunction(
                            function_name=m.name,
                            category=res.category.value if res else "",
                            cpp_target=res.cpp_target if res else "",
                        )
                        cpp.status = ConversionStatus.FAILED
                        cpp.compile_errors = (
                            f"类依赖转换失败（{', '.join(failed_deps)}），无法转换 {cls}"
                        )
                        report.functions[m.name] = cpp
                    print(
                        f"  转换类 {cls}（{len(methods)} 个方法）... 依赖失败: "
                        f"{', '.join(failed_deps)}",
                        flush=True,
                    )
                    continue

                converted_classes.add(cls)
                print(
                    f"  转换类 {cls}（{len(methods)} 个方法）...",
                    end=" ", flush=True,
                )
                start = time.monotonic()
                class_funcs = self._convert_class(
                    cls, methods, classification, trace_log, output_dir, graph
                )
                log(f"convert_class:{cls}", start)
                all_ok = True
                for mname, cpp_func in class_funcs.items():
                    report.functions[mname] = cpp_func
                    if cpp_func.status in (
                        ConversionStatus.COMPILED,
                        ConversionStatus.TESTED,
                        ConversionStatus.REVIEWED,
                    ):
                        converted.add(mname)
                        # 注册方法声明（header 里是裸名，用点号后的短方法名匹配）
                        decl = self._extract_declaration(
                            cpp_func.header or "", mname.split(".")[-1]
                        )
                        if decl:
                            converted_decls[mname] = decl
                    else:
                        all_ok = False
                # 注册整类声明（含真实字段名），供依赖方（如 show 引用
                # Rectangle.height_/length_）注入 ground truth，避免猜错字段名
                if all_ok:
                    sample = next(iter(class_funcs.values()))
                    if sample.header:
                        converted_decls[cls] = sample.header
                print("OK" if all_ok else "FAILED")
                continue

            print(f"  转换 {name} ...", end=" ", flush=True)
            start = time.monotonic()
            # 传入已转换依赖的真实声明，防止调用方猜错依赖签名（缺陷 6）
            dep_signatures = self._build_dep_signatures(
                func.calls, graph, converted_decls
            )
            cpp_func = self.convert_function(
                func, result, trace_log, output_dir, graph,
                dep_signatures=dep_signatures or None,
            )
            log(f"convert:{name}", start)
            report.functions[name] = cpp_func
            # 只把"成功转换"的加入 converted（依赖检查语义：
            # failed 的依赖不能视为已就绪，否则调用方会基于坏依赖继续）。
            if cpp_func.status in (
                ConversionStatus.COMPILED,
                ConversionStatus.TESTED,
                ConversionStatus.REVIEWED,
            ):
                converted.add(name)
                decl = self._extract_declaration(cpp_func.header or "", name)
                if decl:
                    converted_decls[name] = decl
            print(cpp_func.status.value)

        return report

    def convert_function(
        self,
        func: FuncSymbol,
        classification: ClassificationResult,
        trace_log: TraceLog | None,
        output_dir: str,
        graph: ProjectGraph,
        dep_signatures: dict[str, str] | None = None,
    ) -> CppFunction:
        """转换单个函数，运行完整的 generate->compile->test->review 循环。

        dep_signatures: 已转换依赖函数名 -> 其 .h 中的真实声明行，
            注入调用方 prompt，避免依赖签名不一致（缺陷 6）。
        """
        name = func.name
        category = classification.category
        cpp_target = classification.cpp_target
        safe_name = self._safe_filename(name)

        cpp_func = CppFunction(
            function_name=name,
            category=category.value,
            cpp_target=cpp_target,
        )

        # 判断是否需要数值测试（有返回值追踪 + 非库/非stub 类别）
        has_output_trace = self._has_output_trace(name, trace_log)
        needs_test = (
            category in (FuncCategory.LLM_GENERATED, FuncCategory.CPP_BUILTIN)
            and has_output_trace
        )
        if not needs_test:
            cpp_func.skipped_test = True

        # ---- 1. 生成 C++ ----
        # 收集项目内依赖（该函数调用的其他函数），告知 LLM 需 #include 而非重定义
        dependencies = [
            c for c in func.calls if c in graph.functions and c != name
        ]
        # 落盘依赖：集成阶段做文件粒度检查（调用被跳过文件 -> 级联跳过），
        # 避免 undefined reference
        cpp_func.calls = list(dependencies)
        # 生成失败自动重试一次：服务端响应波动真实存在（main 生成实测 52~105s，
        # 硬超时后线程仍在跑），超时/异常多半是服务端波动而非 prompt 问题，
        # 直接重试大概率成功。两次都失败才判 FAILED。
        code = None
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                code = self._generator.generate(
                    func, category, cpp_target,
                    trace_log if needs_test else None,
                    dependencies=dependencies,
                    dep_signatures=dep_signatures,
                )
                break
            except Exception as exc:
                last_exc = exc
                print(
                    f"  生成失败（第 {attempt + 1} 次）: {exc}，重试...",
                    flush=True,
                )
        if code is None:
            cpp_func.status = ConversionStatus.FAILED
            cpp_func.compile_errors = f"生成失败: {last_exc}"
            return cpp_func

        header, source = code["header"], code["source"]

        # 确定性类型守卫：用 trace 证据改写"标量依赖被容器打印包裹"的调用点。
        # deepseek-v4-flash 概率性忽略 prompt 里的依赖返回类型提示（两次实证：
        # 把返回 bool 的 implicit_keys/explicit_keys/dict_values 用 print_container()
        # range-for 迭代导致编译失败），这里不依赖 LLM 猜对，直接按证据改写。
        source = self._apply_type_guard(source, func, trace_log)

        # 冻结测试：确定性构造（golden-run oracle，repair 不重写）
        test_source = ""
        if needs_test:
            cases = sample_test_cases(trace_log, name)
            test_source = (
                build_test_source(name, f"{safe_name}.h", func.params, cases) or ""
            )
            if not test_source:
                cpp_func.skipped_test = True
        cpp_func.header, cpp_func.source = header, source
        cpp_func.test_source = test_source
        cpp_func.status = ConversionStatus.GENERATED
        self._write_files(output_dir, safe_name, header, source, test_source)

        # ---- 2. 编译检查 + 修复循环 ----
        ok, header, source, test_source, errors, compile_attempts = (
            self._compile_loop(
                func, category, header, source, test_source,
                output_dir, safe_name, needs_test, dependencies,
            )
        )
        cpp_func.attempts += compile_attempts
        if not ok:
            cpp_func.compile_errors = errors
            cpp_func.status = ConversionStatus.FAILED
            # 仍写入最终代码，并同步 report：磁盘是 repair 产物（_compile_loop
            # 返回的 source），cpp_func.source 若停在 generate 初版会导致
            # report 与磁盘不一致，调试被误导（实证：main 磁盘 auto&&/*ik vs
            # report auto/ik 差 9 字符）。
            cpp_func.header, cpp_func.source = header, source
            self._write_files(output_dir, safe_name, header, source, test_source)
            return cpp_func

        cpp_func.status = ConversionStatus.COMPILED
        cpp_func.compile_errors = ""

        # ---- 3. 数值测试 + 修复循环 ----
        if needs_test and test_source:
            ok, header, source, test_source, test_result, test_attempts = (
                self._test_loop(
                    func, category, header, source, test_source,
                    output_dir, safe_name, name, graph, dependencies,
                )
            )
            cpp_func.attempts += test_attempts
            self._write_files(output_dir, safe_name, header, source, test_source)
            cpp_func.test_result = test_result

            if not ok:
                cpp_func.status = ConversionStatus.FAILED
                cpp_func.compile_errors = test_result.error if test_result else ""
                # 同步 report 与磁盘（_test_loop 返回的 source 是最后修复版）
                cpp_func.header, cpp_func.source = header, source
                return cpp_func

            cpp_func.status = ConversionStatus.TESTED

        # ---- 4. 审查门（拒绝 -> 修复 -> 重验证 -> 再审查，有界）----
        final_ok, header, source, notes, approved, final_attempts = (
            self._review_gate(
                header, source,
                lambda h, s, err: self._repair_function(
                    func, category, h, s, err, dependencies,
                    output_dir, safe_name, test_source,
                ),
                lambda h, s: self._quick_verify(
                    h, s, test_source, output_dir, safe_name,
                    needs_test, name, graph,
                ),
                cpp_func.attempts,
            )
        )
        cpp_func.attempts = final_attempts
        # 最终产物再过一次类型守卫并写盘：generate 后已应用，但 repair/review
        # 返回的版本绕过守卫（LLM 每次输出形式不同，repair 版可能引入新的
        # 空格打印/标量迭代）。统一在最终写盘前保证格式对齐。
        source = self._apply_type_guard(source, func, trace_log)
        self._write_files(output_dir, safe_name, header, source, test_source)
        cpp_func.header, cpp_func.source = header, source
        cpp_func.review_notes = notes
        cpp_func.review_approved = approved
        if final_ok:
            cpp_func.status = ConversionStatus.REVIEWED
        else:
            cpp_func.status = ConversionStatus.FAILED
            cpp_func.compile_errors = notes
        return cpp_func

    def _convert_class(
        self,
        cls: str,
        methods: list[FuncSymbol],
        classification: ClassificationReport,
        trace_log: TraceLog | None,
        output_dir: str,
        graph: ProjectGraph,
    ) -> dict[str, CppFunction]:
        """以类为单元转换一个类的所有方法（py2many 式）。

        一次生成整个类文件 Foo.h/Foo.cpp（声明 + 定义全部方法），
        测试期望值确定性构造，产出 {方法名: CppFunction}。
        """
        cpp_funcs: dict[str, CppFunction] = {}
        for m in methods:
            result = classification.results.get(m.name)
            category = result.category if result else FuncCategory.LLM_GENERATED
            cpp_target = result.cpp_target if result else ""
            cpp_funcs[m.name] = CppFunction(
                function_name=m.name,
                category=category.value,
                cpp_target=cpp_target,
            )

        class_methods = {m.name for m in methods}
        # 类依赖：方法调用的项目内函数，排除本类方法
        dependencies = sorted(
            {
                c for m in methods for c in m.calls
                if c in graph.functions and c not in class_methods
            }
        )
        # 落盘依赖（含本类方法，文件粒度下不影响）：集成阶段检查调用被跳过
        # 文件时用，与 _convert_function 的 cpp_func.calls 口径一致
        for m in methods:
            cpp_funcs[m.name].calls = sorted(
                {c for c in m.calls if c in graph.functions and c != m.name}
            )

        # ---- 1. 生成整个类 ----
        # 分类提示：非 LLM 生成的方法（stub / cpp_builtin / cpp_library）告诉
        # 生成器怎么处理，避免整类生成时把它们当 llm_generated 猜实现。
        # 只为非 llm_generated 方法注入，fixture（全 llm_generated）零回归。
        hints: dict[str, tuple[str, str]] = {}
        for m in methods:
            result = classification.results.get(m.name)
            if result and result.category != FuncCategory.LLM_GENERATED:
                hints[m.name] = (result.category.value, result.cpp_target)

        try:
            code = self._generator.generate_class(
                methods, cls, trace_log, dependencies, hints
            )
        except Exception as exc:
            for cpp in cpp_funcs.values():
                cpp.status = ConversionStatus.FAILED
                cpp.compile_errors = f"生成失败: {exc}"
            return cpp_funcs

        header, source = code["header"], code["source"]

        # ---- 2. 冻结测试：逐方法确定性构造 ----
        test_sources: dict[str, str] = {}
        for m in methods:
            result = classification.results.get(m.name)
            category = result.category if result else FuncCategory.LLM_GENERATED
            needs_test = (
                category in (FuncCategory.LLM_GENERATED, FuncCategory.CPP_BUILTIN)
                and self._has_output_trace(m.name, trace_log)
            )
            if not needs_test:
                cpp_funcs[m.name].skipped_test = True
                continue
            cases = sample_test_cases(trace_log, m.name)
            ts = build_test_source(m.name, f"{cls}.h", m.params, cases) or ""
            if not ts:
                cpp_funcs[m.name].skipped_test = True
                continue
            test_sources[m.name] = ts
            cpp_funcs[m.name].test_source = ts

        self._write_files(output_dir, cls, header, source, "")
        for mname, ts in test_sources.items():
            self._write_test_file(output_dir, self._safe_filename(mname), ts)

        # ---- 3. 编译检查 + 修复循环（整个类文件）----
        compile_ok, header, source, errors, attempts = self._compile_class_loop(
            cls, methods, header, source, dependencies, output_dir
        )
        for cpp in cpp_funcs.values():
            cpp.attempts += attempts
        if not compile_ok:
            for cpp in cpp_funcs.values():
                cpp.status = ConversionStatus.FAILED
                cpp.compile_errors = errors
                cpp.header, cpp.source = header, source
            return cpp_funcs

        # ---- 4. 数值测试 + 修复循环（逐方法，修复共享类文件）----
        test_ok, header, source, results, test_attempts = self._test_class_loop(
            cls, methods, header, source, dependencies, output_dir, graph,
            test_sources,
        )
        for cpp in cpp_funcs.values():
            cpp.attempts += test_attempts
        for m in methods:
            cpp_funcs[m.name].test_result = results.get(m.name)
            cpp_funcs[m.name].header, cpp_funcs[m.name].source = header, source
        if not test_ok:
            for cpp in cpp_funcs.values():
                cpp.status = ConversionStatus.FAILED
                cpp.compile_errors = (
                    results.get(cpp.function_name).error
                    if results.get(cpp.function_name) else "测试失败"
                )
            return cpp_funcs

        # ---- 5. 审查门（整个类审查一次，结果赋给所有方法）----
        final_ok, header, source, notes, approved, final_attempts = (
            self._review_gate(
                header, source,
                lambda h, s, err: self._repair_class(
                    cls, methods, h, s, err, dependencies, output_dir
                ),
                lambda h, s: self._quick_verify_class(
                    h, s, test_sources, output_dir, cls, graph
                ),
                cpp_funcs[methods[0].name].attempts,
            )
        )
        for cpp in cpp_funcs.values():
            cpp.attempts = final_attempts
            cpp.header, cpp.source = header, source
            cpp.review_notes = notes
            cpp.review_approved = approved
            if final_ok:
                cpp.status = ConversionStatus.REVIEWED
            else:
                cpp.status = ConversionStatus.FAILED
                cpp.compile_errors = notes
        return cpp_funcs

    # ------------------------------------------------------------------
    # 审查门
    # ------------------------------------------------------------------

    def _review_gate(
        self, header, source, repair_call, verify_call, attempts
    ):
        """审查门：审查拒绝时以审查意见强制修复并重新验证，最多 max_attempts 轮。

        参数:
            repair_call: (header, source, error) -> (new_header, new_source)
                         须自行写盘（供 verify 从磁盘读）
            verify_call: (header, source) -> (ok, error)
            attempts:    当前累计修复次数

        对所有函数统一生效（不再区分"首次通过"与"修复过"）：编译测试通过
        后仍必须过审查，审查拒绝 -> 修复 -> 重验证，直到批准或耗尽 max_attempts。
        修复后仍不通过 -> FAILED（缺陷 2 要求的强制力：fib approved=False
        却照常 REVIEWED 的情况不再出现）。审查网络/调用失败仅记录并放行，
        不判 FAILED。

        返回: (final_ok, header, source, notes, approved, final_attempts)
        """
        notes = "审查通过"
        approved = True
        for _ in range(self._max_attempts):
            try:
                review = self._generator.review(header, source)
            except Exception as exc:
                return (
                    True, header, source,
                    f"审查跳过（调用失败）: {exc}", False, attempts,
                )
            notes = review["notes"]
            if review["approved"]:
                return True, header, source, notes, True, attempts

            # 审查拒绝：以审查意见修复 -> 写盘 -> 重新验证
            approved = False
            try:
                header, source = repair_call(header, source, notes)
            except Exception as exc:
                notes = f"{notes}\n[修复失败: {exc}]"
                return False, header, source, notes, approved, attempts
            attempts += 1
            ok, error = verify_call(header, source)
            if not ok:
                return False, header, source, notes, approved, attempts

        return False, header, source, notes, approved, attempts

    def _repair_function(
        self, func, category, header, source, error, dependencies,
        output_dir, safe_name, test_source,
    ):
        """审查门用：以审查意见修复单个函数（不动测试），写盘后返回新代码。"""
        code = self._generator.repair(
            func, header, source, error, category, dependencies=dependencies,
        )
        header, source = code["header"], code["source"]
        self._write_files(output_dir, safe_name, header, source, test_source)
        return header, source

    def _repair_class(
        self, cls, methods, header, source, error, dependencies, output_dir,
    ):
        """审查门用：以审查意见修复整个类（不动测试），写盘后返回新代码。"""
        code = self._generator.repair_class(
            methods, cls, header, source, error, dependencies,
        )
        header, source = code["header"], code["source"]
        self._write_files(output_dir, cls, header, source, "")
        return header, source

    def _quick_verify(
        self, header, source, test_source, output_dir, safe_name,
        needs_test, name, graph,
    ):
        """快速验证（审查门用）：编译检查 + 数值测试，不修复。"""
        ok, errors = self._compile_check(output_dir, safe_name)
        if not ok:
            return False, errors
        if needs_test and test_source:
            temp_dir = make_temp_dir()
            ok, errors = self._compile_test(
                output_dir, safe_name, name, graph, temp_dir
            )
            if not ok:
                return False, errors
            exe_path = os.path.join(temp_dir, f"test_{safe_name}")
            if os.name == "nt":
                exe_path += ".exe"
            passed, stdout, stderr = run_test(exe_path)
            if not passed:
                return False, (
                    f"Test failed.\nstdout:\n{stdout}\nstderr:\n{stderr}"
                )
        return True, ""

    def _quick_verify_class(
        self, header, source, test_sources, output_dir, cls, graph
    ):
        """快速验证整个类的所有方法测试（审查门用），不修复。"""
        ok, errors = self._compile_check(output_dir, cls)
        if not ok:
            return False, errors
        for mname, ts in test_sources.items():
            safe_name = self._safe_filename(mname)
            temp_dir = make_temp_dir()
            ok, errors = self._compile_test(
                output_dir, safe_name, mname, graph, temp_dir
            )
            if not ok:
                return False, errors
            exe_path = os.path.join(temp_dir, f"test_{safe_name}")
            if os.name == "nt":
                exe_path += ".exe"
            passed, stdout, stderr = run_test(exe_path)
            if not passed:
                return False, (
                    f"Test failed.\nstdout:\n{stdout}\nstderr:\n{stderr}"
                )
        return True, ""

    # ------------------------------------------------------------------
    # 编译 / 测试循环
    # ------------------------------------------------------------------

    def _compile_loop(
        self, func, category, header, source, test_source,
        output_dir, safe_name, needs_test, dependencies,
    ):
        """编译检查 + 修复循环。

        返回 (ok, header, source, test_source, errors, attempts)。
        测试期望值冻结，repair 不重写 test_source。
        """
        errors = ""
        attempts = 0
        for attempt in range(self._max_attempts):
            ok, errors = self._compile_check(output_dir, safe_name)
            if ok:
                return True, header, source, test_source, "", attempts
            # 修复（只改实现，不动测试）
            attempts += 1
            if attempt < self._max_attempts - 1:
                try:
                    code = self._generator.repair(
                        func, header, source, errors, category,
                        dependencies=dependencies,
                    )
                except Exception as exc:
                    return False, header, source, test_source, (
                        f"{errors}\n[repair 失败: {exc}]"
                    ), attempts
                header, source = code["header"], code["source"]
                self._write_files(output_dir, safe_name, header, source, test_source)
        return False, header, source, test_source, errors, attempts

    def _test_loop(
        self, func, category, header, source, test_source,
        output_dir, safe_name, name, graph, dependencies,
    ):
        """数值测试 + 修复循环。

        返回 (ok, header, source, test_source, test_result, attempts)。
        测试期望值冻结，repair 不重写 test_source。
        """
        temp_dir = make_temp_dir()
        test_result = None
        attempts = 0

        for attempt in range(self._max_attempts):
            # 编译：函数 + 依赖 + 测试
            ok, errors = self._compile_test(
                output_dir, safe_name, name, graph, temp_dir
            )
            if not ok:
                test_result = TestResult(passed=False, error=errors)
                attempts += 1
                if attempt < self._max_attempts - 1:
                    try:
                        code = self._generator.repair(
                            func, header, source, errors, category,
                            dependencies=dependencies,
                        )
                    except Exception as exc:
                        test_result = TestResult(
                            passed=False,
                            error=f"{errors}\n[repair 失败: {exc}]",
                        )
                        return False, header, source, test_source, test_result, attempts
                    header, source = code["header"], code["source"]
                    self._write_files(
                        output_dir, safe_name, header, source, test_source
                    )
                    continue
                return False, header, source, test_source, test_result, attempts

            # 运行测试
            exe_path = os.path.join(temp_dir, f"test_{safe_name}")
            if os.name == "nt":
                exe_path += ".exe"

            passed, stdout, stderr = run_test(exe_path)
            test_result = TestResult(
                passed=passed,
                actual=stdout[:500],
                error=stderr[:500] if not passed else "",
            )

            if passed:
                return True, header, source, test_source, test_result, attempts

            # 测试失败，修复（只改实现，不动测试）
            attempts += 1
            error_msg = f"Test failed.\nstdout:\n{stdout}\nstderr:\n{stderr}"
            if attempt < self._max_attempts - 1:
                try:
                    code = self._generator.repair(
                        func, header, source, error_msg, category,
                        dependencies=dependencies,
                    )
                except Exception as exc:
                    test_result = TestResult(
                        passed=False,
                        error=f"{error_msg}\n[repair 失败: {exc}]",
                    )
                    return False, header, source, test_source, test_result, attempts
                header, source = code["header"], code["source"]
                self._write_files(
                    output_dir, safe_name, header, source, test_source
                )
                continue

            return False, header, source, test_source, test_result, attempts

        return False, header, source, test_source, test_result, attempts

    def _compile_class_loop(
        self, cls, methods, header, source, dependencies, output_dir,
    ):
        """编译检查整个类文件 Foo.cpp + 修复循环。

        返回 (ok, header, source, errors, attempts)。
        """
        errors = ""
        attempts = 0
        for attempt in range(self._max_attempts):
            ok, errors = self._compile_check(output_dir, cls)
            if ok:
                return True, header, source, "", attempts
            attempts += 1
            if attempt < self._max_attempts - 1:
                try:
                    code = self._generator.repair_class(
                        methods, cls, header, source, errors, dependencies
                    )
                except Exception as exc:
                    return False, header, source, (
                        f"{errors}\n[repair 失败: {exc}]"
                    ), attempts
                header, source = code["header"], code["source"]
                self._write_files(output_dir, cls, header, source, "")
        return False, header, source, errors, attempts

    def _test_class_loop(
        self, cls, methods, header, source, dependencies, output_dir,
        graph, test_sources,
    ):
        """逐方法编译并运行测试，失败则修复整个类文件。

        返回 (ok, header, source, results, attempts)；
        results: {方法名: TestResult}。
        """
        results: dict[str, TestResult] = {}
        attempts = 0

        for m in methods:
            test_source = test_sources.get(m.name)
            if not test_source:
                continue
            safe_name = self._safe_filename(m.name)  # Foo_bar
            temp_dir = make_temp_dir()

            for attempt in range(self._max_attempts):
                ok, errors = self._compile_test(
                    output_dir, safe_name, m.name, graph, temp_dir
                )
                if not ok:
                    results[m.name] = TestResult(passed=False, error=errors)
                    attempts += 1
                    if attempt < self._max_attempts - 1:
                        try:
                            code = self._generator.repair_class(
                                methods, cls, header, source, errors, dependencies
                            )
                        except Exception as exc:
                            results[m.name] = TestResult(
                                passed=False,
                                error=f"{errors}\n[repair 失败: {exc}]",
                            )
                            return False, header, source, results, attempts
                        header, source = code["header"], code["source"]
                        self._write_files(output_dir, cls, header, source, "")
                        continue
                    return False, header, source, results, attempts

                exe_path = os.path.join(temp_dir, f"test_{safe_name}")
                if os.name == "nt":
                    exe_path += ".exe"
                passed, stdout, stderr = run_test(exe_path)
                results[m.name] = TestResult(
                    passed=passed,
                    actual=stdout[:500],
                    error=stderr[:500] if not passed else "",
                )
                if passed:
                    break

                # 测试失败，修复整个类（不动测试）
                attempts += 1
                error_msg = f"Test failed.\nstdout:\n{stdout}\nstderr:\n{stderr}"
                if attempt < self._max_attempts - 1:
                    try:
                        code = self._generator.repair_class(
                            methods, cls, header, source, error_msg, dependencies
                        )
                    except Exception as exc:
                        results[m.name] = TestResult(
                            passed=False,
                            error=f"{error_msg}\n[repair 失败: {exc}]",
                        )
                        return False, header, source, results, attempts
                    header, source = code["header"], code["source"]
                    self._write_files(output_dir, cls, header, source, "")
                    continue
                return False, header, source, results, attempts

        return True, header, source, results, attempts

    # ------------------------------------------------------------------
    # 编译辅助
    # ------------------------------------------------------------------

    def _compile_check(self, output_dir: str, safe_name: str) -> tuple[bool, str]:
        """编译检查（仅编译不链接，用 -c 避免需要 main 函数）。"""
        source_path = os.path.join(output_dir, f"{safe_name}.cpp")
        if not os.path.exists(source_path):
            return False, f"源文件不存在: {source_path}"

        temp_dir = make_temp_dir()
        obj_path = os.path.join(temp_dir, f"{safe_name}.o")
        ok, errors = compile_cpp(
            [source_path], obj_path,
            extra_flags=["-c"],  # 仅编译，不链接
            include_dirs=[output_dir],
        )
        # 清理临时 .o
        try:
            os.remove(obj_path)
            os.rmdir(temp_dir)
        except OSError:
            pass
        return ok, errors

    def _compile_test(
        self, output_dir, safe_name, name, graph, temp_dir
    ) -> tuple[bool, str]:
        """编译测试：函数/类 + 依赖 + 测试文件。"""
        # 类方法 Foo.bar -> 源文件是类文件 Foo.cpp
        source_base = self._dep_file_name(name)
        source_path = os.path.join(output_dir, f"{source_base}.cpp")
        test_path = os.path.join(output_dir, "tests", f"test_{safe_name}.cpp")

        if not os.path.exists(test_path):
            return False, f"测试文件不存在: {test_path}"

        # 收集依赖的 .cpp 文件（被调用的项目内函数）
        files = [source_path]
        deps = self._collect_deps(name, graph)
        for dep in deps:
            dep_path = os.path.join(output_dir, f"{self._dep_file_name(dep)}.cpp")
            if os.path.exists(dep_path) and dep_path not in files:
                files.append(dep_path)
        files.append(test_path)

        exe_path = os.path.join(temp_dir, f"test_{safe_name}")
        if os.name == "nt":
            exe_path += ".exe"

        return compile_cpp(files, exe_path, include_dirs=[output_dir])

    # ------------------------------------------------------------------
    # 文件 / 图辅助
    # ------------------------------------------------------------------

    @staticmethod
    def _write_files(output_dir, safe_name, header, source, test_source):
        """写入 .h / .cpp / test .cpp 文件（测试文件统一放 tests/ 子目录）。"""
        with open(os.path.join(output_dir, f"{safe_name}.h"), "w", encoding="utf-8") as f:
            f.write(header)
        with open(os.path.join(output_dir, f"{safe_name}.cpp"), "w", encoding="utf-8") as f:
            f.write(source)
        Converter._write_test_file(output_dir, safe_name, test_source)

    @staticmethod
    def _write_test_file(output_dir, safe_name, test_source):
        """写入单个测试文件 tests/test_<safe_name>.cpp。"""
        if not test_source:
            return
        tests_dir = os.path.join(output_dir, "tests")
        os.makedirs(tests_dir, exist_ok=True)
        with open(
            os.path.join(tests_dir, f"test_{safe_name}.cpp"), "w", encoding="utf-8"
        ) as f:
            f.write(test_source)

    @staticmethod
    def _apply_type_guard(source: str, func: FuncSymbol, trace_log: TraceLog | None) -> str:
        """确定性类型守卫（证据驱动，不依赖 LLM 猜对类型）。

        问题背景（docs/main-entry-generation.md）：LLM 生成 main 时看到多个相似的
        keys/values 打印语句，统一套用 print_container() 模式，忽略 prompt 里注入的
        依赖返回类型提示，把返回 bool 的函数（implicit_keys/explicit_keys/dict_values）
        当容器 range-for 迭代，编译报 'begin' was not declared with Container=bool。

        这里用 golden-run trace 的返回类型做确定性改写，保证 main 输出与 Python
        逐行对齐。已实证 deepseek-v4-flash 概率性忽略类型提示，生成两种错误：

        标量依赖（bool/int/str...）被当容器迭代：
            print_container(implicit_keys());                  ->  std::cout << ...
            for (const auto& k : implicit_keys()) cout << k;   ->  std::cout << ...
        bool 用 ? "True" : "False" 对齐 Python 的 True/False。

        容器依赖（list/set/...）被 range-for 空格打印，与 Python 的 [a, b, c]
        格式不符（Python 方括号 + 逗号+空格）：
            for (const auto& x : bubble_sort(unsorted)) cout << x << " ";
              ->  std::cout << '['; { bool __first=true; for(...x...) {
                     if (!__first) cout << ", "; __first=false; cout << x; }
                     std::cout << ']';
        与 LLM 惯用的 print_container 输出格式一致。

        正确代码（LLM 直接写 std::cout << (dep() ? "True" : "False") 或
        print_container(dep(...))）不含以下待改模式，不会被误改。
        """
        if not trace_log:
            return source
        import re

        for dep in sorted(func.calls):
            traces = trace_log.traces.get(dep)
            if not traces or not traces[0].output:
                continue
            rtype = traces[0].output.type
            dep_re = re.escape(dep)

            if rtype in ("list", "set", "tuple", "dict"):
                # ---- 容器：空格打印 → Python 风格 [a, b, c] ----
                # 形式 0（实证 2026-08-14）：赋值后 range-for 迭代变量。
                #   auto&& dv = dict_values();
                #   std::cout << "dict_values = [";
                #   bool first = true;
                #   for (const auto& v : *dv) { ... }   <- repair 误加解引用 *
                # 容器结构本身正确（[a, b, c] 打印与 Python 一致），唯一问题
                # 是 repair 对非指针类型误加 * 导致编译失败。去掉迭代处的 *var。
                for m0 in re.finditer(
                    rf"\b(\w+)\s*=\s*{dep_re}\s*\([^)]*\)\s*;", source
                ):
                    v0 = m0.group(1)
                    source = re.sub(
                        rf"for\s*\([^{{}}]*?:\s*\*\s*{re.escape(v0)}\s*\)",
                        lambda mm, v=v0: mm.group(0).replace(f"*{v}", v),
                        source,
                    )
                # 形式 1：for (const auto& x : dep(args)) cout << x << " ";
                m = re.search(
                    rf"for\s*\(.*?:\s*({dep_re}\s*\([^)]*\))\s*\)"
                    rf"\s*std::cout\s*<<\s*(\w+)\s*<<\s*\" \";",
                    source,
                )
                if m:
                    rng, var = m.group(1), m.group(2)
                    source = re.sub(
                        rf"for\s*\(.*?:\s*{re.escape(rng)}\s*\)"
                        rf"\s*std::cout\s*<<\s*{var}\s*<<\s*\" \";",
                        (
                            f"std::cout << '['; {{ bool __first = true; "
                            f"for (const auto& {var} : {rng}) {{ "
                            f"if (!__first) std::cout << \", \"; __first = false; "
                            f"std::cout << {var}; }} std::cout << ']'; }}"
                        ),
                        source,
                    )
                    continue
                # 形式 2：T var = dep(args); 后跟索引 for 空格打印
                #   for (size_t i = 0; i < var.size(); ++i) {
                #       if (i != 0) std::cout << ' ';
                #       std::cout << var[i];
                #   }
                assign = re.search(
                    rf"\b(\w+)\s*=\s*({dep_re}\s*\([^)]*\))\s*;", source
                )
                if assign:
                    var = assign.group(1)
                    for_pat = re.compile(
                        rf"for\s*\(.*?{re.escape(var)}\.size\(\).*?\)\s*\{{"
                        rf".*?std::cout\s*<<\s*{re.escape(var)}\s*\[\s*\w+\s*\]\s*;"
                        rf".*?\}}",
                        re.S,
                    )
                    fm = for_pat.search(source)
                    if fm:
                        block = fm.group(0)
                        # 仅空格分隔（body 含 << ' ' 或 << " "，无逗号）才改写
                        if (
                            ("<< ' '" in block or '<< " "' in block)
                            and ", " not in block
                        ):
                            idx_m = re.search(
                                rf"std::cout\s*<<\s*{re.escape(var)}\s*\[\s*(\w+)\s*\]",
                                block,
                            )
                            if idx_m:
                                idx = idx_m.group(1)
                                repl = (
                                    f"std::cout << '['; "
                                    f"for (size_t {idx} = 0; {idx} < {var}.size(); "
                                    f"++{idx}) {{ if ({idx} != 0) std::cout << \", \"; "
                                    f"std::cout << {var}[{idx}]; }} "
                                    f"std::cout << ']';"
                                )
                                source = source.replace(block, repl)
                continue

            # ---- 标量：print_ 包裹 / range-for 迭代 → 直接输出 ----
            if rtype == "bool":
                repl = f'std::cout << ({dep}() ? "True" : "False")'
            else:
                repl = f"std::cout << {dep}()"
            # 1) print_xxx(dep());  →  repl;
            source = re.sub(
                rf"print_\w+\s*\(\s*{dep_re}\s*\(\s*\)\s*\)\s*;",
                repl + ";",
                source,
            )
            # 2) for (const auto& k : dep()) <单语句 body>;  →  repl;
            # 注意 range 括号内可能含嵌套调用括号（implicit_keys() 自身），
            # 不能用 [^)]*；用非贪婪 .*? 匹配到分隔冒号（回溯可跳过 ::）。
            source = re.sub(
                rf"for\s*\(.*?:\s*{dep_re}\s*\(\s*\)\s*\)\s*[^{{;]*;",
                repl + ";",
                source,
            )
            # 3) 赋值后迭代 auto 变量（实证 2026-08-14，第 5 种形态）：
            #   auto ik = implicit_keys();            （或 auto&& ik = ...）
            #   std::cout << "implicit_keys = {";
            #   bool first = true;
            #   for (const auto& kv : ik) { ... }     （或 : *ik）
            #   std::cout << "}" << std::endl;
            # 标量被当容器迭代是根本错误（bool 无 begin 迭代器），整段替换为
            # 直接输出。label 去掉容器符号（{ [），bool 用 ? "True" : "False"。
            m3 = re.search(
                rf"(?P<ind>[ \t]*)auto(?:\s*&+\s*)?\s*(\w+)\s*=\s*{dep_re}\s*\(\s*\)\s*;"
                rf"\s*std::cout\s*<<\s*(\"[^\"]*\")\s*;"
                rf"(?:\s*(?:bool\s+)?\w+\s*=\s*(?:true|false)\s*;)?"
                rf"\s*for\s*\([^{{}}]*?:\s*\*?\s*\2\s*\)\s*\{{(?s:.*?)\}}"
                rf"(?:\s*std::cout\s*<<\s*[\"'][\])}}][\"']\s*<<\s*std::endl\s*;)?",
                source,
                re.S,
            )
            if m3:
                # group(0) 已含前导缩进（(?P<ind>) 捕获），替换必须显式带回
                # indent，否则改写行会贴左（实证缩进消失）。
                indent = m3.group("ind")
                inner = m3.group(3).strip('"').rstrip('{[')
                if rtype == "bool":
                    repl3 = (
                        f'{indent}std::cout << "{inner}" << '
                        f'({dep}() ? "True" : "False") << std::endl;'
                    )
                else:
                    repl3 = (
                        f'{indent}std::cout << "{inner}" << {dep}() << std::endl;'
                    )
                # first 声明形式（bool 前缀）必须保留：LLM 在第一个块声明
                # bool first = true;，后续块复用 first = true;（无 bool）。
                # 守卫删除声明会让复用块（含未被守卫改写的真容器迭代块，
                # 如 bubble_sort 的 for 块）first 悬空编译失败。保留声明，
                # 复用形式（无 bool）不补，避免重复声明。
                m_first = re.search(
                    rf"\bbool\s+(\w+)\s*=\s*(true|false)\s*;", m3.group(0)
                )
                if m_first:
                    repl3 = (
                        f"{indent}bool {m_first.group(1)} = {m_first.group(2)};\n"
                        + repl3
                    )
                source = re.sub(re.escape(m3.group(0)), repl3, source)
        return source

    @staticmethod
    def _safe_filename(name: str) -> str:
        """把函数名转为安全的文件名（类方法 ClassName.method -> ClassName_method）。"""
        return name.replace(".", "_")

    @staticmethod
    def _extract_declaration(header: str, name: str) -> str:
        """从 .h 内容提取函数/方法的真实 C++ 声明行（供依赖方精确调用）。

        只取声明主体：去掉尾部分号与常见包装（const、&、*、默认参数值）。
        找不到返回空串（如 stub 抛异常形式仍可提取）。
        """
        for line in header.splitlines():
            line = line.strip()
            if not line or line.startswith(("#", "//", "/*", "*")):
                continue
            if line.startswith(("class ", "struct ")):
                continue
            if "(" not in line or ")" not in line:
                continue
            if name not in line:
                continue
            # 去掉尾部分号
            decl = line.rstrip().rstrip(";").strip()
            return decl
        return ""

    @staticmethod
    def _class_base(name: str) -> str:
        """类方法名 Foo.bar -> Foo；普通函数原样返回。"""
        return name.split(".")[0] if "." in name else name

    @classmethod
    def _build_dep_signatures(
        cls,
        calls: list[str],
        graph: "ProjectGraph",
        converted_decls: dict[str, str],
    ) -> dict[str, str]:
        """构建依赖签名注入表：依赖名 -> 已转换的真实声明。

        方法依赖（Foo.bar）会先注入父类声明（真实字段名），再注入方法声明；
        否则 LLM 只能靠猜（py2many 实测猜成 height 而实际字段是 height_）。
        只收集项目内已转换的依赖（converted_decls 里才查得到）。
        """
        dep_signatures: dict[str, str] = {}
        for d in (c for c in calls if c in graph.functions):
            parts: list[str] = []
            if "." in d:
                base = cls._class_base(d)
                if base in converted_decls:
                    parts.append(converted_decls[base])
            if d in converted_decls:
                parts.append(converted_decls[d])
            if parts:
                dep_signatures[d] = "\n".join(parts)
        return dep_signatures

    @staticmethod
    def _dep_file_name(dep: str) -> str:
        """依赖函数名 -> 源文件名（不含扩展）：Foo.bar -> Foo（类文件），fib -> fib。"""
        return dep.split(".")[0] if "." in dep else dep

    @staticmethod
    def _has_output_trace(name: str, trace_log: TraceLog | None) -> bool:
        """检查函数是否有带返回值的追踪记录。"""
        if not trace_log or name not in trace_log.traces:
            return False
        return any(call.output for call in trace_log.traces[name])

    @staticmethod
    def _collect_deps(name: str, graph: ProjectGraph) -> list[str]:
        """收集函数的所有传递依赖（它调用的项目内函数）。"""
        visited: set[str] = set()
        Converter._collect_deps_recursive(name, graph, visited)
        visited.discard(name)  # 排除自身
        return sorted(visited)

    @staticmethod
    def _collect_deps_recursive(name, graph, visited):
        for callee in graph.call_graph.get(name, []):
            if callee in graph.functions and callee not in visited:
                visited.add(callee)
                Converter._collect_deps_recursive(callee, graph, visited)

    @staticmethod
    def _topo_sort(graph: ProjectGraph) -> list[str]:
        """拓扑排序：被依赖的函数排在前面（DFS 后序）。"""
        visited: set[str] = set()
        result: list[str] = []

        def visit(node: str) -> None:
            if node in visited:
                return
            visited.add(node)
            for callee in graph.call_graph.get(node, []):
                if callee in graph.functions:
                    visit(callee)
            result.append(node)

        for name in graph.functions:
            visit(name)

        return result
