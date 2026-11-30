import * as echarts from 'echarts/core';
import {
    PieChart,
    BarChart,
    LineChart,
    ScatterChart
} from 'echarts/charts';
import {
    TitleComponent,
    LegendComponent,
    TooltipComponent,
    GridComponent,
    MarkAreaComponent,
    MarkLineComponent,
    MarkPointComponent,
    // 滑选缩放：点位画像里的时序图要能拖区间
    DataZoomComponent,
    // 数据集组件
    DatasetComponent,
    // 内置数据转换器组件 (filter, sort)
    TransformComponent
} from 'echarts/components';
import {LabelLayout, UniversalTransition} from 'echarts/features';
import {CanvasRenderer} from 'echarts/renderers';
import type {
    // 系列类型的定义后缀都为 SeriesOption
    PieSeriesOption,
    BarSeriesOption,
    LineSeriesOption,
    ScatterSeriesOption
} from 'echarts/charts';
import type {
    // 组件类型的定义后缀都为 ComponentOption
    TitleComponentOption,
    LegendComponentOption,
    TooltipComponentOption,
    GridComponentOption,
    DatasetComponentOption,
    MarkAreaComponentOption,
    MarkLineComponentOption,
    MarkPointComponentOption,
    DataZoomComponentOption,
} from 'echarts/components';
import type {
    ComposeOption,
} from 'echarts/core';

// 注册必须的组件
echarts.use([
    TitleComponent,
    LegendComponent,
    TooltipComponent,
    GridComponent,
    MarkAreaComponent,
    MarkLineComponent,
    MarkPointComponent,
    DataZoomComponent,
    DatasetComponent,
    TransformComponent,
    PieChart,
    BarChart,
    LineChart,
    ScatterChart,
    LabelLayout,
    UniversalTransition,
    CanvasRenderer
]);
// 宽松的 option 类型：图表组件内部在字面量中直接写 trigger/padding 等字段，
// 严格的 ComposeOption 会因字面量拓宽报错，这里转出 echarts 官方的 ECBasicOption。
export type { EChartsCoreOption } from 'echarts/core';

// 通过 ComposeOption 来组合出一个只有必须组件和图表的 Option 类型
export type ECOption = echarts.ComposeOption<
    | PieSeriesOption
    | BarSeriesOption
    | LineSeriesOption
    | ScatterSeriesOption
    | TitleComponentOption
    | LegendComponentOption
    | TooltipComponentOption
    | GridComponentOption
    | DatasetComponentOption
    | MarkAreaComponentOption
    | MarkLineComponentOption
    | MarkPointComponentOption
    | DataZoomComponentOption
>;

// 深层合并方法
export function deepMerge(target: any, source: any) {
    if (typeof source === 'function') return source;
    if (typeof target !== 'object' || target === null) return source;
    if (typeof source !== 'object' || source === null) return target;

    const result = Array.isArray(target) ? [...target] : {...target};

    for (const key in source) {
        if (source.hasOwnProperty(key)) {
            if (typeof source[key] === 'function') {
                result[key] = source[key];
            } else if (Array.isArray(source[key])) {
                if (key === 'series' && Array.isArray(target[key])) {
                    result[key] = target[key].map((targetItem, index) =>
                        source[key][index] ? deepMerge(targetItem, source[key][index]) : targetItem
                    );
                } else {
                    result[key] = source[key];
                }
            } else if (typeof source[key] === 'object' && source[key] !== null) {
                result[key] = result[key] || {};
                result[key] = deepMerge(result[key], source[key]);
            } else {
                result[key] = source[key];
            }
        }
    }
    return result;
}
// 计算百分比
export const getPercent = (data: any[]) => {
    if (!data?.length) return
    let total = 0
    let percent = 0
    data.forEach((v: any) => {
        v.value= Number(v.value)
        total += v.value
    })
    // 最后一条用减法取，避免小数对不上100的情况
    data.forEach((v: any, i: number) => {
        if (i === data.length - 1) {
            return v.percent = v.value ? parseFloat((100 - percent).toFixed(2)) : 0
        }
        v.percent = Number((v.value / total * 100).toFixed(2)) || 0
        percent += v.percent
    })
}

export default echarts
