# 平面地形底图

默认底图 `world_terrain.jpg` 使用 Natural Earth 的 1∶1000 万 Shaded Relief Basic（SR_LR）和同系列 Ocean 海岸数据。地形阴影按原生 16200 × 8100 分辨率着色，陆地为暖灰色，海面为低饱和蓝灰色。棋盘的阵营色、地块边界和编号由 Godot 单独叠加。

原图每度 45 像素，完整覆盖西经 180° 至东经 180°、北纬 90° 至南纬 90°，与棋盘的等距圆柱投影一致。地块轮廓源自 MapChart，两套海岸在细小岛屿和河口处可能略有差异。

[地形阴影数据](https://www.naturalearthdata.com/downloads/10m-shaded-relief/10m-shaded-relief-basic/) · [海洋数据](https://www.naturalearthdata.com/downloads/10m-physical-vectors/10m-ocean/) · [Natural Earth 公共领域使用说明](https://www.naturalearthdata.com/about/terms-of-use/)

## 地块轮廓

`board_tiles.json` 部分陆地和岛屿的轮廓改绘自 [MapChart.net](https://www.mapchart.net/) 导出的 `img/MapChart_Map.svg` 和 `img/regions.json`。来源标注为 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)，由这些路径改绘的轮廓沿用同一许可。

改绘将 SVG 路径转换为 `[经度, 纬度]`，按原棋盘分区切分或合并，并简化顶点。海区以原分区为起点，裁去 MapChart 陆地及棋盘陆地覆盖的部分。原海区与海岸之间的近岸水域按相邻海区补齐，其中渤海、黄海沿岸的空白划入 `P-0`。缺少可用路径的岛屿使用原棋盘的标记轮廓。

海区的 `polygons` 用于填充和点击判定，`outlines` 记录实际边界，包括被海区包围的岛岸。内部切分线只参与填充。
中国和俄罗斯一带的棋盘内部分界以 img/china.jpg 和 img/ru.jpg 为视觉参考，并用 Natural Earth 一级行政区数据对齐经纬度。行政区跨越多个游戏地块时，按原棋盘的归属处理。R8–R10 同时参考中亚行政区边界。 [Natural Earth 行政区数据](https://www.naturalearthdata.com/downloads/10m-cultural-vectors/)
