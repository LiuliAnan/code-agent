"""确定性测试驱动：遗传算法求解目标字符串。

原项目 genetic_algorithm.py 的主程序（while 1 无限循环 + datetime 时间戳）
输出不确定，无法做 golden-run 比对。本驱动固定随机种子与代数，
把演化过程做成确定性输出，复用原项目的全部纯函数。

用法:
    python main.py
"""

import numpy as np

from genetic_algorithm import (
    bestfitness,
    bestgen,
    calculate_fitness,
    create_population,
    crossover,
    mutation,
    regeneration,
    selection,
)


def main() -> None:
    # 固定随机种子，保证 Python 侧 golden-run 与集成比对稳定
    np.random.seed(33)

    target = "Hello World!"
    max_population = 10
    mutation_rate = 0.2
    generations = 200

    panjang_target = len(target)

    print("Target Word :", target)
    print("Max Population :", max_population)
    print("Mutation Rate :", mutation_rate)
    print("----------------------------------------------")
    print("The Best\tFitness")
    print("----------------------------------------------")

    # 初始种群 + 父代选择
    populasi = create_population(target, int(max_population), panjang_target)
    parent = selection(populasi)

    print("{}\t{}%".format(bestgen(parent), round(bestfitness(parent), 2)))

    for _ in range(generations):
        child = crossover(parent, target, panjang_target)
        mutant = mutation(child, target, float(mutation_rate), panjang_target)

        # 无改进则跳过本轮
        if bestfitness(parent) >= bestfitness(mutant):
            continue

        populasi = regeneration(mutant, populasi)
        parent = selection(populasi)
        print("{}\t{}%".format(bestgen(parent), round(bestfitness(parent), 2)))

        if bestfitness(mutant) >= 100:
            break


if __name__ == "__main__":
    main()
