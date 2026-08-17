import json
import os

from code_agent.agent.models import Observation
from code_agent.pipeline.integrator import Integrator
from code_agent.tools.base import Tool


class IntegrateProjectTool(Tool):
    """集成 C++ 项目：生成 CMakeLists.txt，构建可执行文件，验证输出。

    确定性工具，整合转换阶段生成的所有 .cpp 文件为一个可执行文件，
    并与原始 Python 程序的输出比对验证端到端正确性。
    """

    name = "integrate_project"

    def execute(self, arguments: dict) -> Observation:
        cpp_dir = arguments.get("cpp_dir", "")
        project_path = arguments.get("project_path", "")
        entry_point = arguments.get("entry_point", "main")

        if not cpp_dir:
            return Observation(
                success=False,
                content="缺少必需参数: 'cpp_dir'（转换输出目录）",
            )
        if not project_path:
            return Observation(
                success=False,
                content="缺少必需参数: 'project_path'（原始 Python 项目目录）",
            )

        try:
            integrator = Integrator()
            result = integrator.integrate(cpp_dir, project_path, entry_point)
        except Exception as exc:
            return Observation(
                success=False,
                content=f"集成失败: {exc}",
            )

        # 持久化集成结果
        result_path = os.path.join(cpp_dir, "integration_result.json")
        try:
            with open(result_path, "w", encoding="utf-8") as f:
                json.dump(
                    result.model_dump(),
                    f,
                    indent=2,
                    ensure_ascii=False,
                )
        except OSError:
            result_path = ""

        success = result.build_success and result.run_success
        return Observation(
            success=success,
            content=result.summary(),
            metadata={
                "build_success": result.build_success,
                "run_success": result.run_success,
                "output_matches": result.output_matches,
                "build_method": result.build_method,
                "result_path": result_path,
            },
        )
