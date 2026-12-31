import json

from sqlalchemy import func

from ..models import Simulation, Template
from ..storage import Store, encode
from ._common import _matches


class RecipeRepository(Store):
    def recipe_ids(self):
        """只读取编号，保留已删除的模板版本。"""
        return {
            row[0]
            for model in (Template, Simulation)
            for row in self.db.rows(model, columns=(model.id,))
        }

    def recipes(self, simulation=False, q=""):
        """
        按标识或名称筛选模拟流程或模板版本并排序。
        Args:
            simulation (bool): True 表示模拟流程，False 表示流程模板，默认为 False。
            q (str): 查询关键字，空字符串表示不按关键字筛选，默认为 ''。
        Returns:
            list: 解码并排序后的流程记录。
        """
        model = Simulation if simulation else Template
        filters = []
        if q:
            name = func.json_unquote(func.json_extract(model.body, "$.recipe.name"))
            filters.append(_matches(q, model.id, name))
        rows = [
            json.loads(row[0])
            for row in self.db.rows(
                model,
                *filters,
                columns=(model.body,),
                order_by=(model.id, model.version),
            )
        ]
        return sorted(rows, key=lambda r: (r.get("file", "~"), r.get("saved_at", "")))

    def put_recipe(self, record, simulation=False):
        """
        写入或更新指定版本的流程记录。
        Args:
            record (dict): 含流程定义及版本信息的保存记录。
            simulation (bool): True 表示模拟流程，False 表示流程模板，默认为 False。
        Returns:
            None: 无返回值。
        """
        model = Simulation if simulation else Template
        body = encode(record)
        recipe = record["recipe"]
        self.db.upsert(
            model,
            dict(body=body),
            id=recipe["id"],
            version=recipe["version"],
            body=body,
        )

    def remove_simulation(self, recipe_id, version):
        """
        删除指定标识和版本的模拟流程。
        Args:
            recipe_id (str): 流程模板标识。
            version (int): 要删除的流程版本号。
        Returns:
            None: 无返回值。
        """
        self.db.remove(
            Simulation, Simulation.id == recipe_id, Simulation.version == version
        )
