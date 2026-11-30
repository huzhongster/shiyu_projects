/**
 * 全局注册的 Element Plus 图标白名单。
 *
 * ## 为什么不 `import * as icons` 全量注册
 *
 * `@element-plus/icons-vue` 一共 293 个图标。整包注册等于把所有 SVG 组件都塞进
 * 主包（图标 chunk 会从几十 KB 涨到几百 KB），而且 `app.component()` 循环 293 次
 * 在启动时是纯浪费。这里只列**本项目实际用到**的图标，新增图标时在这里补一行，
 * 忘记补的后果是模板里 `<el-icon><Foo /></el-icon>` 渲染空白（Vue 会警告
 * Failed to resolve component），很容易发现，不会静默出错。
 *
 * 命名按 EP 官方语义：`Arrow*` 方向、`Circle*` 状态、`Document*` 文件、
 * `Chat*` 对话、`Data*` 图表。用到的名字都经 `node -e` 核对过存在于 2.3.2。
 */
export {
  // 增删改
  Plus,
  Minus,
  Remove,
  Close,
  Check,
  Delete,
  Edit,
  EditPen,
  // 检索与筛选
  Search,
  Filter,
  Select,
  Star,
  // 刷新 / 加载 / 状态
  Refresh,
  RefreshRight,
  Loading,
  CircleCheck,
  CircleCheckFilled,
  CircleClose,
  CircleCloseFilled,
  Warning,
  WarningFilled,
  InfoFilled,
  Finished,
  // 方向
  ArrowDown,
  ArrowUp,
  ArrowLeft,
  ArrowRight,
  ArrowRightBold,
  Right,
  Fold,
  Expand,
  Sort,
  // 文件与传输
  Document,
  DocumentCopy,
  DocumentAdd,
  DocumentRemove,
  CopyDocument,
  Download,
  Upload,
  UploadFilled,
  FolderOpened,
  FolderAdd,
  Files,
  Paperclip,
  Printer,
  Share,
  Link,
  View,
  // 对话与智能
  ChatDotRound,
  ChatLineRound,
  ChatDotSquare,
  Promotion,
  VideoPause,
  MagicStick,
  Opportunity,
  Position,
  Microphone,
  Connection,
  Compass,
  Aim,
  // 数据与图表
  DataAnalysis,
  DataLine,
  DataBoard,
  TrendCharts,
  Histogram,
  PieChart,
  Odometer,
  Grid,
  Rank,
  Collection,
  // 对象与配置
  Setting,
  SetUp,
  Tools,
  Operation,
  List,
  Menu,
  Box,
  Cpu,
  Monitor,
  // 产线实时数据（长城搬过来的侧边栏图标）
  OfficeBuilding,
  Guide,
  Coin,
  Money,
  User,
  UserFilled,
  Lock,
  Key,
  Ticket,
  Tickets,
  Memo,
  Notebook,
  Calendar,
  Clock,
  Timer,
  Bell,
  Sunny,
  More,
  MoreFilled,
  SwitchButton,
  Management,
} from '@element-plus/icons-vue';
