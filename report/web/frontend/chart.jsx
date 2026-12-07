import {useLayoutEffect, useRef} from "react";
import {format} from "./shared";

const seriesStyles = {
  standard: ["--chart-primary", []],
  nav: ["--chart-primary", []],
  stress: ["--chart-secondary", [8, 3]],
  benchmark: ["--chart-reference", [3, 4]],
};

function dateTicks(context, points, x, right, backtest) {
  const last = points.length - 1;
  const limit = Math.min(points.length, backtest ? 2 : 5);
  const indexes = (count) => Array.from({length: count}, (_, tick) =>
    Math.round(last * tick / Math.max(1, count - 1)));
  const months = indexes(limit).map((index) => points[index].date.slice(0, 7));
  const fullDate = backtest || limit === 1 || new Set(months).size < months.length;
  for (let count = limit; count > 0; count--) {
    const ticks = indexes(count).map((index, tick) => {
      const align = tick === 0 ? "left" : tick === count - 1 ? "right" : "center";
      const at = align === "right" ? right : x(index);
      const label = fullDate ? points[index].date : points[index].date.slice(0, 7);
      const width = context.measureText(label).width;
      const start = at - width * (align === "left" ? 0 : align === "right" ? 1 : .5);
      return {align, at, label, start, end: start + width};
    });
    if (ticks.every((tick, index) => index === 0 || tick.start >= ticks[index - 1].end + 8)) return ticks;
  }
  return [];
}

export default function Chart({points, keys, selected, backtest = false, onSelect, label, id, mode = "nav", logScale = false, axisGutter = 0}) {
  const canvas = useRef(null);
  const plot = useRef(null);
  const redraw = useRef(null);

  useLayoutEffect(() => {
    const element = canvas.current;
    redraw.current = () => {
      const width = element.clientWidth;
      const height = element.clientHeight;
      if (!width || !height || !points.length) return;
      const ratio = window.devicePixelRatio || 1;
      const context = element.getContext("2d");
      element.width = Math.round(width * ratio);
      element.height = Math.round(height * ratio);
      context.scale(ratio, ratio);

      const style = getComputedStyle(element);
      const probe = element.firstElementChild;
      const palette = new Map();
      function color(token) {
        if (!palette.has(token)) {
          probe.style.color = "var(" + token + ")";
          palette.set(token, getComputedStyle(probe).color);
        }
        return palette.get(token);
      }
      const last = points.length - 1;
      const transform = logScale ? Math.log : (value) => value;
      const inverse = logScale ? Math.exp : (value) => value;
      const isDrawable = (value) => Number.isFinite(value) && (!logScale || value > 0);
      let min = backtest ? 0.995 : mode === "nav" ? Infinity : 0;
      let max = backtest ? 1.005 : mode === "nav" ? -Infinity : 0;
      let hasData = false;
      for (const point of points) {
        for (const key of keys) {
          if (!isDrawable(point[key])) continue;
          hasData = true;
          const value = transform(point[key]);
          min = Math.min(min, value);
          max = Math.max(max, value);
        }
      }
      if (!hasData) {
        plot.current = null;
        context.fillStyle = color("--muted");
        context.font = `${style.fontSize} ${style.getPropertyValue("--font-sans")}`;
        context.fillText("此范围无有效数据", 12, 28);
        return;
      }
      if (!backtest && mode === "nav" && !logScale) {
        min = Math.floor(min * 20) / 20;
        max = Math.ceil(max * 20) / 20;
      }
      if (min === max) {
        min -= mode === "nav" ? .025 : .01;
        max += mode === "drawdown" ? 0 : mode === "nav" ? .025 : .01;
      }
      const tickLabel = (value) => mode === "nav" || mode === "ic" ? format(value, 3) :
        `${format(value * 100, 1)}${mode === "excess" ? " pp" : "%"}`;
      context.font = `${style.fontSize} ${style.getPropertyValue("--font-mono")}`;
      const left = Math.max(axisGutter, Math.ceil(Math.max(context.measureText(tickLabel(inverse(min))).width,
        context.measureText(tickLabel(inverse(max))).width)) + 14);
      const top = 15, right = width - 12, bottom = height - 28;
      if (right <= left || bottom <= top) { plot.current = null; return; }
      const x = (index) => left + (backtest ? (index + 1) / points.length : index / Math.max(1, last)) * (right - left);
      const y = (value) => bottom - (transform(value) - min) / (max - min) * (bottom - top);
      plot.current = {left, width: right - left, offset: backtest ? 1 : 0};

      context.fillStyle = color("--muted");
      context.textAlign = "right";
      for (let tick = 0; tick <= 4; tick++) {
        const value = inverse(min + (max - min) * tick / 4);
        const ordinate = y(value);
        context.strokeStyle = color("--chart-grid");
        context.beginPath();
        context.moveTo(left, ordinate);
        context.lineTo(right, ordinate);
        context.stroke();
        context.fillText(tickLabel(value), left - 7, ordinate + 4);
      }
      for (const {label, at, align} of dateTicks(context, points, x, right, backtest)) {
        context.textAlign = align;
        context.fillText(label, at, height - 8);
      }

      for (const key of [...keys].reverse()) {
        const [token, dash] = seriesStyles[key];
        context.strokeStyle = color(token);
        context.lineWidth = key === "standard" || key === "nav" ? 2 : 1.5;
        context.setLineDash(dash);
        context.beginPath();
        let contiguous = backtest;
        if (contiguous) context.moveTo(left, y(1));
        points.forEach((point, index) => {
          const value = point[key];
          if (!isDrawable(value)) { contiguous = false; return; }
          if (contiguous) context.lineTo(x(index), y(value));
          else context.moveTo(x(index), y(value));
          contiguous = true;
        });
        context.stroke();
        if (last === 0 && isDrawable(points[0][key])) {
          context.fillStyle = color(token);
          context.beginPath();
          context.arc(x(0), y(points[0][key]), 2, 0, 2 * Math.PI);
          context.fill();
        }
      }

      if (selected == null) return;
      const index = Math.max(0, Math.min(selected, last));
      if (!backtest) {
        context.strokeStyle = color("--chart-reference");
        context.lineWidth = 1;
        context.setLineDash([3, 3]);
        context.beginPath();
        context.moveTo(x(index), top);
        context.lineTo(x(index), bottom);
        if (isDrawable(points[index][keys[0]])) {
          const primary = y(points[index][keys[0]]);
          context.moveTo(left, primary);
          context.lineTo(right, primary);
        }
        context.stroke();
        context.setLineDash([]);
      }
      for (const key of keys) {
        if (!isDrawable(points[index][key])) continue;
        context.fillStyle = color(seriesStyles[key][0]);
        context.beginPath();
        context.arc(x(index), y(points[index][key]), 3, 0, 2 * Math.PI);
        context.fill();
      }
    };
    redraw.current();
  }, [points, keys, selected, backtest, mode, logScale, axisGutter]);

  useLayoutEffect(() => {
    const draw = () => redraw.current();
    const scheme = matchMedia("(prefers-color-scheme: dark)");
    const observer = new ResizeObserver(draw);
    observer.observe(canvas.current);
    const rootTheme = new MutationObserver(draw);
    rootTheme.observe(document.documentElement, {attributes: true, attributeFilter: ["data-theme"]});
    scheme.addEventListener("change", draw);
    return () => {
      observer.disconnect();
      rootTheme.disconnect();
      scheme.removeEventListener("change", draw);
    };
  }, []);

  function move(event) {
    if (!onSelect || !plot.current) return;
    const {left, width, offset: first} = plot.current;
    const offset = event.clientX - event.currentTarget.getBoundingClientRect().left;
    const index = Math.round((offset - left) / width * (points.length - 1 + first)) - first;
    onSelect(Math.max(0, Math.min(points.length - 1, index)));
  }

  function keyDown(event) {
    if (!onSelect || !["ArrowLeft", "ArrowRight", "Home", "End", "Escape"].includes(event.key)) return;
    event.preventDefault();
    const last = points.length - 1;
    if (event.key === "Escape") onSelect(null);
    else if (event.key === "Home" || event.key === "End") onSelect(event.key === "Home" ? 0 : last);
    else onSelect(Math.max(0, Math.min(last, (selected ?? last) + (event.key === "ArrowLeft" ? -1 : 1))));
  }

  return (
    <canvas ref={canvas} id={id} role="img" aria-label={label} tabIndex={onSelect ? 0 : undefined}
      onPointerMove={move} onClick={move} onPointerLeave={() => onSelect?.(null)} onKeyDown={keyDown}
      onBlur={() => onSelect?.(null)}><span /></canvas>
  );
}

export function Sparkline({values, tone}) {
  const ref = useRef(null);
  useLayoutEffect(() => {
    const element = ref.current;
    function draw() {
      const {width, height} = element.getBoundingClientRect();
      if (!width || !height || values.length < 2) return;
      const ratio = window.devicePixelRatio || 1;
      element.width = Math.round(width * ratio);
      element.height = Math.round(height * ratio);
      const ctx = element.getContext("2d");
      ctx.scale(ratio, ratio);
      ctx.strokeStyle = getComputedStyle(element).color;
      ctx.lineJoin = "round";
      ctx.lineWidth = 1.4;
      const min = Math.min(...values);
      const spread = Math.max(...values) - min;
      ctx.beginPath();
      values.forEach((value, index) => {
        const x = 1 + (width - 2) * index / (values.length - 1);
        const y = spread ? height - 2 - (value - min) / spread * (height - 4) : height / 2;
        ctx.lineTo(x, y);
      });
      ctx.stroke();
    }
    draw();
    const size = new ResizeObserver(draw);
    size.observe(element);
    const theme = new MutationObserver(draw);
    theme.observe(document.documentElement, {attributes: true, attributeFilter: ["data-theme"]});
    const scheme = matchMedia("(prefers-color-scheme: dark)");
    scheme.addEventListener("change", draw);
    return () => { size.disconnect(); theme.disconnect(); scheme.removeEventListener("change", draw); };
  }, [values]);
  return <canvas ref={ref} className="metric-sparkline" data-tone={tone} aria-hidden="true" />;
}
