"""Smart stop board rendering: a live HTML page and a terminal view."""

from __future__ import annotations

from .models import BoardResponse

_STATUS_LABEL = {
    "in_service": "In service",
    "at_stop": "At stop",
    "approaching": "Approaching",
    "service_suspended": "SERVICE SUSPENDED",
    "out_of_service": "Out of service",
}


def status_label(status: str) -> str:
    return _STATUS_LABEL.get(status, status)


def render_board_text(board: BoardResponse) -> str:
    """Plain-text board for a terminal view."""
    lines = [
        f"  Route {board.route_name}  ·  {board.direction_label}",
        f"  Active buses: {board.active_buses}   Updated: {board.updated_at}",
        "  " + "-" * 56,
    ]
    for s in board.stops:
        if s.eta_minutes is None:
            eta = "   --"
        elif s.eta_minutes < 0.5:
            eta = "  Due"
        else:
            eta = f"{s.eta_minutes:5.1f}m"
        bus = f"({s.serving_bus})" if s.serving_bus else ""
        lines.append(f"  {s.sequence:>2}. {s.name_en:<26} {eta}  {bus}")
    lines.append("  " + "-" * 56)
    lines.append(f"  {board.attribution}")
    return "\n".join(lines)


BOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Route 307 - Smart Stop Board</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: "Segoe UI", system-ui, sans-serif;
    background: #05070d; color: #e6edf3; display: flex; justify-content: center;
    padding: 24px;
  }
  .board {
    width: 100%; max-width: 680px; background: #0b1120;
    border: 1px solid #1f2a44; border-radius: 16px; overflow: hidden;
    box-shadow: 0 20px 60px rgba(0,0,0,.5);
  }
  .head {
    display: flex; justify-content: space-between; align-items: center;
    padding: 18px 22px; background: linear-gradient(90deg,#102a4c,#0b1120);
    border-bottom: 1px solid #1f2a44;
  }
  .route { font-size: 30px; font-weight: 800; letter-spacing: 1px; }
  .route span { color: #ffd34d; }
  .dir { font-size: 13px; color: #9fb3d1; text-align: right; }
  .meta { display:flex; gap:18px; padding: 10px 22px; font-size: 12px; color:#8aa0bf;
          border-bottom: 1px solid #141d33; }
  table { width: 100%; border-collapse: collapse; }
  td { padding: 13px 22px; border-bottom: 1px solid #111a2e; font-size: 17px; }
  .seq { color:#60769a; width: 36px; }
  .name { font-weight: 600; }
  .zh { color:#7f93b5; font-size: 13px; margin-left: 8px; }
  .eta { text-align: right; font-variant-numeric: tabular-nums; font-weight: 700;
         color:#49d17a; white-space: nowrap; }
  .eta.due { color:#ffd34d; }
  .eta.none { color:#4a5a78; }
  .bus { color:#6c82a6; font-size: 12px; margin-left:10px; }
  .susp { color:#ff5c5c; font-weight:800; letter-spacing:1px; }
  .foot { padding: 12px 22px; font-size: 11px; color:#6c82a6; background:#080d18;
          display:flex; justify-content:space-between; }
  .dot { width:8px; height:8px; border-radius:50%; background:#49d17a; display:inline-block;
         margin-right:6px; animation: blink 1.4s infinite; }
  @keyframes blink { 50% { opacity: .3; } }
</style>
</head>
<body>
  <div class="board">
    <div class="head">
      <div class="route">Route <span id="route">307</span></div>
      <div class="dir" id="dir">&nbsp;</div>
    </div>
    <div class="meta">
      <div><span class="dot"></span><span id="buses">0</span> buses live</div>
      <div>Updated <span id="updated">--</span></div>
    </div>
    <table><tbody id="rows"></tbody></table>
    <div class="foot">
      <div id="attr">&nbsp;</div>
      <div>CyberTransit</div>
    </div>
  </div>
<script>
async function tick() {
  try {
    const r = await fetch('/api/board', {cache: 'no-store'});
    const b = await r.json();
    document.getElementById('route').textContent = b.route_name;
    document.getElementById('dir').textContent = b.direction_label;
    document.getElementById('buses').textContent = b.active_buses;
    document.getElementById('updated').textContent = (b.updated_at || '').replace('T',' ').slice(0,19);
    document.getElementById('attr').textContent = b.attribution;
    const rows = b.stops.map(s => {
      let eta, cls;
      if (s.eta_minutes === null) { eta = '--'; cls = 'eta none'; }
      else if (s.eta_minutes < 0.5) { eta = 'Due'; cls = 'eta due'; }
      else { eta = s.eta_minutes.toFixed(1) + ' min'; cls = 'eta'; }
      const bus = s.serving_bus ? `<span class="bus">${s.serving_bus}</span>` : '';
      return `<tr>
        <td class="seq">${s.sequence}</td>
        <td><span class="name">${s.name_en}</span><span class="zh">${s.name_zh}</span></td>
        <td class="${cls}">${eta}${bus}</td></tr>`;
    }).join('');
    document.getElementById('rows').innerHTML = rows;
  } catch (e) { /* server not ready yet */ }
}
tick(); setInterval(tick, 1000);
</script>
</body>
</html>
"""
