from pydantic import BaseModel, Field


class IntegrationResult(BaseModel):
    """项目集成结果。

    记录 CMake 生成、构建、运行、输出比对的完整结果。
    """

    cmake_path: str = ""                          # CMakeLists.txt 路径
    executable_path: str = ""                     # 生成的可执行文件路径
    build_method: str = ""                        # 构建方式: "cmake" 或 "g++"
    build_success: bool = False                   # 构建是否成功
    build_output: str = ""                        # 构建输出 / 错误信息
    run_success: bool = False                     # 运行是否成功
    run_output: str = ""                          # C++ 程序运行输出
    expected_output: str = ""                     # Python 程序运行输出（期望值）
    output_matches: bool = False                  # 输出是否匹配
    source_files: list[str] = Field(default_factory=list)    # 参与编译的 .cpp 文件
    skipped_files: list[str] = Field(default_factory=list)   # 跳过的文件（转换失败的函数）

    def summary(self) -> str:
        """生成可读摘要。"""
        lines = ["集成结果:"]
        lines.append(f"  构建方式: {self.build_method}")
        lines.append(f"  构建成功: {'是' if self.build_success else '否'}")
        if self.executable_path:
            lines.append(f"  可执行文件: {self.executable_path}")

        if self.source_files:
            lines.append(f"  编译文件 ({len(self.source_files)}): {', '.join(self.source_files)}")
        if self.skipped_files:
            lines.append(f"  跳过文件 ({len(self.skipped_files)}): {', '.join(self.skipped_files)}")

        if self.run_success:
            lines.append(f"  运行成功: 是")
            lines.append(f"  输出匹配: {'是' if self.output_matches else '否（输出有差异）'}")
        elif self.build_success:
            lines.append(f"  运行成功: 否")

        if not self.build_success and self.build_output:
            lines.append(f"  构建错误: {self.build_output[:200]}")

        return "\n".join(lines)
