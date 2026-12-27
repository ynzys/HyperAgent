# 复杂镜头的实现与验收

把技术选择写进已有 custom_motion，避免另建规划文件。先决定哪些对象共用坐标系、哪一刻触发联动、结尾要停留多久。sync_audio 后以实际镜长核对时间，保留用户明确指定的卡点。

例如在 4 秒镜头内，从 (120,360) 沿可见曲线抵达 (940,180)。第 0.2 秒出发，用时 2 秒，抵达时点亮节点。另两路分别延后 0.4 和 0.8 秒，最后一路第 3 秒抵达，留 1 秒展示。检查起点、中点、各次抵达和结尾，特别核对曲线与光点是否重合、标签是否清晰。

## 路径与联动

路径、光点和目标节点用同一 SVG viewBox，光点以自身原点为中心。直接采样画出来的 path，位置只由进度决定。避免回拖时依赖回调执行顺序。下例在建时间轴时采样路径，直接给 GSAP 提供位置，跳播时无需 onUpdate。把示例选择器换成当前镜头的 ID。

```js
const path = document.getElementById("flow-path");
const length = path.getTotalLength();
const start = 0.2, travel = 2, steps = 60;
const points = Array.from({length: steps + 1}, (_, i) => {
  const p = path.getPointAtLength(length * i / steps);
  return {x: p.x, y: p.y};
});
tl.set("#flow-dot", points[0], 0);
for (let i = 1; i <= steps; i++) {
  tl.to("#flow-dot", {...points[i], ease: "none", duration: travel / steps},
        start + (i - 1) * travel / steps);
}
tl.fromTo("#flow-node", {opacity: 0.3}, {opacity: 1, duration: 0.15}, start + travel);
```

按运动时长和帧率选采样数。多路共用同一计算方法，用起点加间隔乘序号计算出发时间。路径描边进度与光点共用起点、时长和缓动。每个镜头的 SVG 定义、选择器和滤镜 ID 使用镜头前缀，文字标签放在模糊或发光容器外。

## 一次提交前

- 使用生成文件的 ../gsap.min.js 和一条 gsap.timeline({paused:true})。镜内时间从零算，动作全部加入后再注册 window.__timelines["镜头ID"] = tl。禁止外部计时器、随机数和自动播放。回拖至零时对象应回到初始位置。
- 沿用生成字体栈或 system-ui, sans-serif。检查 CSS、内联样式及 SVG 的 font-family。不要直接指定未打包的 Microsoft YaHei。字距固定，展开文字时逐字动画 x，避免补间 letterSpacing、宽高、top 或 left。位移和缩放使用 x、y、scale，透明度使用 opacity。
- 对照用户原话核对关键动作、转场衔接、旁白和字幕起止、结尾停留。修改时保留其余内容。若同类错误涉及多镜，按 scene_ids 一起修复后再提交。
