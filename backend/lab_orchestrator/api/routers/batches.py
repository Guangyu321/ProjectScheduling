"""批次接口。"""

from fastapi import APIRouter

from ..dependencies import Service, write_router
from ..schemas import batch as schemas

router = APIRouter(tags=["批次"])
write = write_router()


@write.post("/runs/reserve-key")
def reserve_submission_key(service: Service):
    """为一次新批次提交预留幂等键。"""
    return service.call("reserve_submission_key")


@write.post("/runs", status_code=201)
def create_run(service: Service, body: schemas.CreateRun):
    """
    根据提交键和流程定义创建或查询模拟批次。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        body (CreateRun): 提交键、流程定义、模拟场景、操作人及并行设置。
    Returns:
        dict: 新建或已存在批次的工作站状态。
    """
    return service.call("create", **body.fields())


@write.post("/runs/{run_id}/terminate")
def terminate(service: Service, run_id: str, body: schemas.Terminate):
    """
    终止指定模拟批次并保留已记录的位置。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        run_id (str): 目标批次的运行标识。
        body (Terminate): 发起终止操作的人员信息。
    Returns:
        dict: 操作完成后的工作站状态。
    """
    return service.call("terminate", run_id=run_id, **body.fields())


@write.post("/runs/{run_id}/pause")
def pause(service: Service, run_id: str, body: schemas.Control):
    """
    暂停指定批次的新步骤派发。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        run_id (str): 目标批次的运行标识。
        body (Control): 操作人及预期控制版本。
    Returns:
        dict: 操作完成后的工作站状态。
    """
    return service.call("pause", run_id=run_id, **body.fields())


@write.post("/runs/{run_id}/resume")
def resume(service: Service, run_id: str, body: schemas.Control):
    """
    恢复符合运行条件的批次调度。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        run_id (str): 目标批次的运行标识。
        body (Control): 操作人及预期控制版本。
    Returns:
        dict: 操作完成后的工作站状态。
    """
    return service.call("resume", run_id=run_id, **body.fields())


@write.post("/runs/{run_id}/cancel")
def cancel(service: Service, run_id: str, body: schemas.Cancel):
    """
    提交取消原因并取消尚未启动的步骤。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        run_id (str): 目标批次的运行标识。
        body (Cancel): 取消原因、操作人及预期控制版本。
    Returns:
        dict: 操作完成后的工作站状态。
    """
    return service.call("cancel", run_id=run_id, **body.fields())


@write.post("/runs/{run_id}/recover")
def recover(service: Service, run_id: str, body: schemas.Control):
    """
    重新核实指定批次中的命令状态。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        run_id (str): 目标批次的运行标识。
        body (Control): 操作人及预期控制版本。
    Returns:
        dict: 操作完成后的工作站状态。
    """
    return service.call("recover", run_id=run_id, **body.fields())


@write.post("/runs/{run_id}/select")
def select_run(service: Service, run_id: str, body: schemas.SelectRun):
    """
    将并行组内指定的批次切换为当前操作对象。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        run_id (str): 目标批次的运行标识。
        body (SelectRun): 请求切换当前批次的操作人信息。
    Returns:
        dict: 操作完成后的工作站状态。
    """
    if not isinstance(body.actor, str) or not body.actor.strip():
        raise ValueError("请填写操作人")
    return service.call("select_run", run_id=run_id)


router.include_router(write)
