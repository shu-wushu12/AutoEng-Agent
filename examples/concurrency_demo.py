"""离线观察就绪任务补位与资源限流，不调用 MCP。"""

import asyncio

from autoeng_agent.core.scheduler import schedule
from autoeng_agent.core.step_run import StepRun
from autoeng_agent.plan import Plan, PlanStep
from autoeng_agent.workflow import RC


def rc(key, *parents):
    return PlanStep(key, RC, {"resistance_ohm": 1000, "capacitance_farad": 1e-6},
                    depends_on=parents)


async def demo(jobs, permits):
    print(f"\n调度上限 {jobs}，设备名额 {permits}")
    run = StepRun(Plan([rc("slow"), rc("fast"), rc("child", "fast")]))
    equipment = asyncio.Semaphore(permits)

    async def execute(step, inputs):
        key = step.step_id
        async with equipment:
            print("  占用设备", key)
            await asyncio.sleep(0.2 if key == "slow" else 0.01)
            print("  释放设备", key)
            return {"demo": key}

    print(await schedule(run, execute, print, max_concurrency=jobs))


async def main():
    await demo(1, 2)
    await demo(2, 2)
    await demo(2, 1)


if __name__ == "__main__":
    asyncio.run(main())
