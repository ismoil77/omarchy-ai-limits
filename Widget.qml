import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model
import "kit/I18n.js" as I18n
import "kit" as Kit
import "kit/Contrast.js" as Contrast
import "Strings.js" as Strings

// AI usage limits: Claude, Codex and Gemini, whichever are set up on this
// machine. The bar holds the selected AI's main window: its mark in the pace
// colour, a meter of the window used with a tick where an even pace would be
// by now, the percent, and the time to reset. The popup has a switch between
// the AIs and lists every window the account spends against — 5 hours, a day,
// the week, model-scoped windows — each with a one-sentence verdict, its meter,
// reset, pace and forecast. Numbers come from each provider's own usage
// endpoint (limit.py), so every device on the account counts.
//
//   green  - on or under pace, no sign of running out before the reset
//   yellow - ahead of the even pace, or heading past 85% by the reset
//   red    - at the current burn the limit runs out before the reset
//
// Made to be read by people with low vision: text never drops below 13 px
// and scales with the `textSize` setting, every colour used for text is
// pushed to at least WCAG AA contrast on the popup background, and the
// status is also a word and a shape (✓ ▲ ✕) in the popup, never colour alone.
//
//   left click   - open/close the popup
//   middle click - next AI
//   right click  - refresh now
//   popup        - r refreshes, d details, h/l or 1-9 switch AI, Esc closes,
//                  the wheel scrolls
Panel {
  id: root
  moduleName: "ismoil.ai-limits"
  ipcTarget: "ismoil.ai-limits"
  manageIpc: false

  readonly property int pollSeconds: Math.max(60, Number(setting("interval", 90)) || 90)
  readonly property string script: decodeURIComponent(String(Qt.resolvedUrl("limit.py")).replace(/^file:\/\//, ""))
  // The version for the signature, from the manifest so it never drifts.
  FileView { id: manifestFile; path: decodeURIComponent(String(Qt.resolvedUrl("manifest.json")).replace(/^file:\/\//, "")); blockLoading: true }
  readonly property string version: { try { return JSON.parse(manifestFile.text()).version || "" } catch (e) { return "" } }

  readonly property bool vertical: bar ? bar.vertical : false
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family

  // ---- settings
  readonly property var cfg: Model.config({
    language: setting("language", "auto"),
    locale: Qt.locale().name,
    workFrom: setting("workFrom", 8),
    workTo: setting("workTo", 23),
    clock: setting("clock", "24-hour")
  })
  readonly property int fsBar: Math.round(Style.font.body * Math.min(skin.textScale, 1.2))
  // The meter's outline: between the text and the background.
  readonly property color popupLine: Qt.color(Contrast.mix(String(skin.ink), skin.background, 0.45))

  // What limit.py last printed: every AI found on this machine.
  property var payload: ({ selected: "", providers: [] })
  // The AI picked here before limit.py has confirmed it; cleared once it does.
  property string choice: ""
  // limit.py crashed, printed nothing or printed rubbish on its last run: the
  // numbers on screen are then from an earlier run.
  property bool fetchFailed: false
  readonly property var providers: payload.providers
  readonly property string selectedId: {
    for (var i = 0; i < providers.length; i++) if (providers[i].id === choice) return choice
    return payload.selected
  }
  readonly property var emptyInfo: ({ id: "claude", name: "Claude", tool: "Claude Code", cmd: "claude", ok: false, error: "", fetchedAt: 0, plan: "", windows: [] })
  // The selected AI's record: everything below reads this.
  readonly property var info: {
    for (var i = 0; i < providers.length; i++) if (providers[i].id === selectedId) return providers[i]
    return providers.length ? providers[0] : emptyInfo
  }
  function markOf(id) { return id === "codex" ? "◈" : id === "gemini" ? "✦" : "✻" }
  readonly property string marks: markOf(info.id)
  property bool loaded: false
  property real now: Date.now() / 1000
  Kit.ThemePalette { id: themePalette }
  Kit.Look {
    id: skin
    textSize: String(root.setting("textSize", "Normal"))
    animations: root.setting("animations", true) !== false
    fontFamily: root.fontFamily
    themeColors: themePalette.colors
  }

  // The window the bar shows: the 5-hour one where there is one, else the first.
  readonly property var session: Model.mainWindow(info) || { key: "", group: "session", model: "", util: 0, resetsAt: null, window: 18000, rate: null }
  readonly property var sessionPace: Model.pace(session, now, info, cfg)
  // Numbers older than three fetches of the slowest AI (5 min each) mean limit.py is not running at all.
  readonly property bool outdated: info.fetchedAt > 0 && now - info.fetchedAt > Math.max(3 * pollSeconds, 3 * 300)
  readonly property bool stale: loaded && (!info.ok || fetchFailed || outdated)
  readonly property bool hasWindow: Model.mainWindow(info) !== null
  // The 5-hour window owns the bar, but a weekly window that is about to
  // stop you matters more: it shows up beside it while it is yellow or red.
  readonly property var alert: {
    var best = null
    for (var i = 0; i < info.windows.length; i++) {
      var w = info.windows[i]
      if (w.group !== "weekly" || w.key === session.key) continue
      var p = Model.pace(w, now, info, cfg)
      var rank = p.level === "red" ? 2 : p.level === "yellow" ? 1 : 0
      if (rank === 0) continue
      if (!best || rank > best.rank || (rank === best.rank && p.util > best.p.util))
        best = { w: w, p: p, rank: rank }
    }
    return best
  }
  property bool pendingForce: false
  property string pendingSelect: ""
  // The popup shows what matters; the rest of the numbers sit behind "Details".
  property bool details: false

  // The theme's colour for a level, for shapes (the bar has no known backdrop).
  function levelColor(level, base) {
    return level === "red" ? themeColor("red", Commons.Color.urgent)
      : level === "yellow" ? themeColor("yellow", Commons.Color.accent)
      : level === "green" ? themeColor("green", Commons.Color.accent)
      : Util.alpha(base !== undefined ? base : skin.ink, 0.45)
  }

  // The same colour, adjusted to read as text (4.5) or a graphic (3) on `bg`.
  function onPopup(color, min) {
    return Qt.color(Contrast.ensure(String(color), skin.background, min === undefined ? 4.5 : min))
  }
  function levelText(level) { return level === "idle" ? skin.dim : onPopup(levelColor(level), 4.5) }
  function levelFill(level) { return level === "idle" ? root.popupLine : onPopup(levelColor(level), 3) }

  function themeColor(name, fallback) { return skin.themed(name, fallback) }

  readonly property string tooltip: Model.tooltip(providers, loaded, now, cfg)

  // ---------------------------------------------------------------- data
  // A click while a scheduled run is in flight is kept, not dropped.
  function refresh(force, select) {
    if (proc.running) {
      if (force) pendingForce = true
      if (select) pendingSelect = select
      return
    }
    var args = ["python3", "-I", script]
    if (force) args.push("--force")
    if (select) args.push("--select", select)
    var only = String(setting("providers", "all")).replace(/\s+/g, "")
    if (only !== "" && only !== "all") args.push("--providers", only)
    // Off by default: renewing rewrites Claude Code's login file, so the user opts in.
    if (setting("renewLogin", false) === true) args.push("--renew")
    proc.command = args
    proc.running = true
  }

  function apply(text) {
    try {
      var next = JSON.parse(text)
      if (next && Array.isArray(next.providers)) {
        payload = next
        loaded = true
        fetchFailed = false
        notice()
        if (choice !== "" && next.selected === choice) choice = ""
      } else {
        fetchFailed = true
      }
    } catch (e) {
      fetchFailed = true
      console.warn("ismoil.ai-limits", "bad output", e)
    }
    now = Date.now() / 1000
  }

  // Desktop notices: a window about to run out, used up, or open again. The
  // windows used up are remembered even with notices off, so turning them on
  // starts from what is true now.
  property var spentWindows: ({})
  property var noticeQueue: []
  function notice() {
    var r = Model.notices(providers, spentWindows, Date.now() / 1000, cfg)
    spentWindows = r.spent
    if (setting("notify", true) === false || r.say.length === 0) return
    noticeQueue = noticeQueue.concat(r.say)
    say()
  }
  // Every bar runs its own copy of the widget and a shell restart starts them
  // afresh: a folder named after the event lets only the first one speak.
  function say() {
    if (noticeProc.running || noticeQueue.length === 0) return
    var n = noticeQueue[0]
    noticeQueue = noticeQueue.slice(1)
    noticeProc.command = ["sh", "-c",
      'r="${XDG_RUNTIME_DIR:-/tmp}"; find "$r" -maxdepth 1 -type d -name "ismoil-ai-limits-said-*" -mtime +31 -exec rmdir {} \\; 2>/dev/null; ' +
      'mkdir "$r/ismoil-ai-limits-said-$1" 2>/dev/null || exit 0; exec notify-send -a "$2" -- "$3" "$4"',
      "sh", n.key, "AI limits", n.title, n.body.replace(/&/g, "&amp;").replace(/</g, "&lt;")]
    noticeProc.running = true
  }
  Process {
    id: noticeProc
    onRunningChanged: if (!running) root.say()
  }

  // Pick an AI by id, or step through them (direction ±1). limit.py remembers it.
  function select(id) {
    for (var i = 0; i < providers.length; i++) {
      if (providers[i].id !== id) continue
      choice = id
      refresh(false, id)
      return
    }
  }

  function step(direction) {
    if (providers.length < 2) return
    var at = 0
    for (var i = 0; i < providers.length; i++) if (providers[i].id === selectedId) at = i
    select(providers[(at + direction + providers.length) % providers.length].id)
  }

  onOpenedChanged: if (opened) { now = Date.now() / 1000; refresh(false) }

  IpcHandler {
    target: "ismoil.ai-limits"

    function open(): void { root.open() }
    function close(): void { root.close() }
    function toggle(): void { root.toggle() }
    function refresh(): void { root.refresh(true) }
    function next(): void { root.step(1) }
    function previous(): void { root.step(-1) }
    function select(id: string): void { root.select(id) }
  }

  Process {
    id: proc
    stdout: StdioCollector { waitForEnd: true; onStreamFinished: root.apply(text) }
    onRunningChanged: {
      if (running || (!root.pendingForce && root.pendingSelect === "")) return
      var force = root.pendingForce, select = root.pendingSelect
      root.pendingForce = false
      root.pendingSelect = ""
      root.refresh(force, select)
    }
  }

  Timer {
    interval: root.pollSeconds * 1000
    running: true
    repeat: true
    triggeredOnStart: true
    onTriggered: root.refresh(false)
  }

  // The countdowns and pace ticks move between fetches.
  Timer {
    interval: root.opened ? 5000 : 60000
    running: true
    repeat: true
    onTriggered: root.now = Date.now() / 1000
  }

  // Window used, with a tick where an even pace would be by now: fill past
  // the tick is spending faster than the window allows. A faint run after
  // the fill is where the current burn lands by the reset. The outline keeps
  // the empty track visible on any theme.
  component Meter: Item {
    id: meter
    property var p
    property color fill
    property color base
    property color line: Util.alpha(base, 0.5)
    // The popup meter has an outline; the bar's is flat, so it stays crisp at 6 px.
    property bool outlined: true
    property real tickOverhang: barHeight
    // Even whole pixels only: half-pixel edges blur and make a thin bar look slanted.
    function even(v) { return 2 * Math.max(1, Math.round(v / 2)) }
    property real barHeight: even(Style.space(5))
    property bool forecast: true
    // The shaded run past the weekly ceiling is for the popup; the bar's meter stays plain.
    property bool shade: true
    height: barHeight * 2

    Rectangle {
      y: Math.round((meter.height - meter.barHeight) / 2)
      width: Math.round(parent.width)
      height: meter.barHeight
      radius: height / 2
      color: Util.alpha(meter.base, 0.12)
      border.width: meter.outlined ? 1 : 0
      border.color: meter.line
      clip: true

      // Past the ceiling: what this window still allows but the week does not.
      Rectangle {
        visible: meter.shade && meter.p.open && meter.p.capped
        x: parent.width * meter.p.ceiling / 100
        width: parent.width - x
        height: parent.height
        color: Util.alpha(meter.base, 0.28)
        Behavior on x { NumberAnimation { duration: skin.fade; easing.type: Easing.OutCubic } }
      }

      Rectangle {
        visible: meter.forecast && meter.p.open && meter.p.rate > 0 && meter.p.util < 100
        width: parent.width * Math.min(100, meter.p.projected) / 100
        height: parent.height
        radius: parent.radius
        color: Util.alpha(meter.fill, 0.32)
        Behavior on width { NumberAnimation { duration: skin.fade; easing.type: Easing.OutCubic } }
      }

      Rectangle {
        width: meter.p.util <= 0 ? 0 : Math.max(height, parent.width * Math.min(100, meter.p.util) / 100)
        height: parent.height
        radius: parent.radius
        color: meter.fill
        Behavior on width { NumberAnimation { duration: skin.fade; easing.type: Easing.OutCubic } }
        Behavior on color { ColorAnimation { duration: skin.fade } }
      }
    }

    Rectangle {
      visible: meter.p.open
      width: Math.max(2, Math.round(Style.space(3)))
      height: meter.barHeight + meter.even(meter.tickOverhang)
      y: Math.round((meter.height - height) / 2)
      radius: width / 2
      x: Math.round((parent.width - width) * meter.p.target / 100)
      color: meter.base
      Behavior on x { NumberAnimation { duration: skin.fade; easing.type: Easing.OutCubic } }
    }
  }

  // ---------------------------------------------------------------- bar
  implicitWidth: button.implicitWidth

  // The bar draws a line under the widget while its popup is open. Left alone
  // it is 55% of the slot; this makes it span everything the widget paints.
  readonly property real openPanelIndicatorWidth: content.implicitWidth
  readonly property real openPanelIndicatorHeight: content.implicitHeight
  implicitHeight: button.implicitHeight

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: " "
    labelVisible: false
    active: root.opened
    fixedWidth: root.vertical ? -1 : content.implicitWidth + Style.space(7)
    fixedHeight: root.vertical ? content.implicitHeight + Style.space(12) : -1
    tooltipText: root.opened ? "" : root.tooltip
    onPressed: function(b) {
      if (b === Qt.RightButton) root.refresh(true)
      else if (b === Qt.MiddleButton) root.step(1)
      else root.toggle()
    }

    Grid {
      id: content
      anchors.centerIn: parent
      columns: root.vertical ? 1 : 5
      rowSpacing: Style.space(3)
      columnSpacing: Style.space(5)
      horizontalItemAlignment: Grid.AlignHCenter
      verticalItemAlignment: Grid.AlignVCenter
      opacity: root.stale ? 0.55 : 1

      Text {
        textFormat: Text.PlainText
        text: root.marks
        color: root.levelColor(root.sessionPace.level, root.barForeground)
        font.family: root.fontFamily
        font.pixelSize: Math.round(root.fsBar * 1.35)
        renderType: Text.NativeRendering
        Behavior on color { ColorAnimation { duration: skin.fade } }
      }

      Meter {
        visible: !root.vertical
        width: Math.round(Style.space(44))
        barHeight: even(Style.space(5))
        tickOverhang: even(Style.space(3))
        outlined: false
        shade: false
        forecast: false
        p: root.sessionPace
        fill: root.levelColor(root.sessionPace.level, root.barForeground)
        base: root.barForeground
      }

      Text {
        textFormat: Text.PlainText
        text: root.hasWindow ? Math.round(root.sessionPace.util) + "%" : "–"
        color: root.barForeground
        font.family: root.fontFamily
        font.pixelSize: root.fsBar
        font.bold: true
        font.features: { "tnum": 1 }
        renderType: Text.NativeRendering
      }

      Text {
        textFormat: Text.PlainText
        visible: !root.vertical && root.hasWindow
        text: Model.barTime(root.sessionPace, root.session, root.cfg)
        color: Util.alpha(root.barForeground, 0.8)
        font.family: root.fontFamily
        font.pixelSize: root.fsBar
        font.features: { "tnum": 1 }
        renderType: Text.NativeRendering
      }

      // Weekly alert chip: "W89%" (or the model's initial) in its colour.
      Rectangle {
        visible: !!root.alert
        readonly property color tone: root.alert ? root.levelColor(root.alert.p.level) : "transparent"
        width: chipText.implicitWidth + Style.space(8)
        height: chipText.implicitHeight + Style.space(2)
        radius: height / 2
        color: Util.alpha(tone, 0.22)

        Text {
          textFormat: Text.PlainText
          id: chipText
          anchors.centerIn: parent
          text: root.alert
            ? Model.shortName(root.alert.w, root.cfg) + Math.round(root.alert.p.util) + "%"
            : ""
          color: root.barForeground
          font.family: root.fontFamily
          font.pixelSize: root.fsBar
          font.bold: true
          font.features: { "tnum": 1 }
          renderType: Text.NativeRendering
        }
      }
    }
  }

  // ---------------------------------------------------------------- popup
  // The popup keeps the place it opened at while the bar changes under it.
  Kit.PopupAnchor { id: popupAnchor; target: button; open: root.opened }

  KeyboardPanel {
    id: panel
    anchorItem: popupAnchor
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: panel.loadedContent
    contentWidth: panel.fittedContentWidth(skin.popupWidth)
    contentHeight: panel.fittedContentHeight(panel.loadedContentHeight + skin.bottomPad)

    // Built the first time the popup opens, not at shell start on every monitor.
    content: Component {
      PanelKeyCatcher {
        id: keyCatcher
        anchors.fill: parent
        implicitHeight: column.implicitHeight
        onCloseRequested: root.close()
        onTabRequested: function(direction) { root.switchPanel(direction) }
        onTextKey: function(t) {
          t = I18n.latinKey(t)
          if (t === "r") root.refresh(true)
          else if (t === "d") root.details = !root.details
          else if (t === "l") root.step(1)
          else if (t === "h") root.step(-1)
          else if (t >= "1" && t <= "9" && Number(t) <= root.providers.length) root.select(root.providers[Number(t) - 1].id)
        }

        // Large text can outgrow the screen: the card scrolls instead of clipping.
        // Soft edges instead of a hard cut while there is more to scroll.
        Kit.ScrollFade { z: 1; anchors.fill: scroller; flick: scroller }

        Flickable {
          id: scroller
          anchors.fill: parent

          // Reopen at the top, not where it was scrolled to last time.
          Connections {
            target: root
            function onOpenedChanged() { if (root.opened) scroller.contentY = 0 }
          }

          contentWidth: width
          contentHeight: column.implicitHeight + skin.bottomPad
          boundsBehavior: Flickable.StopAtBounds
          clip: true

          Column {
            id: column
            width: parent.width
            spacing: Style.space(12)

            Kit.Header {
              width: parent.width
              look: skin
              glyph: root.marks
              name: Model.headerName(root.info)
              value: root.hasWindow ? Math.round(root.sessionPace.util) + "%" : "—"
              aside: root.hasWindow ? Model.headerAside(root.sessionPace, root.session, root.cfg) : ""
              say: Model.headerText(root.info, root.loaded, root.stale, root.now, root.cfg)
              sayColor: root.stale ? root.onPopup(root.themeColor("red", Commons.Color.urgent)) : skin.dim
              chip: root.hasWindow ? Model.statusText(root.sessionPace, root.cfg) : ""
              tone: root.levelFill(root.sessionPace.level)
              toneText: root.levelText(root.sessionPace.level)
            }

            // ---------- Which AI: a chip each, only when there is a choice ----------
            // One row of equal buttons: a percentage that ticks moves no neighbour.
            Kit.ActionRow {
              visible: root.providers.length > 1
              width: parent.width

              Repeater {
                model: root.providers

                delegate: Kit.ActionButton {
                  id: chip
                  required property var modelData
                  readonly property var mainWindow: Model.mainWindow(modelData)
                  readonly property var mainPace: Model.pace(mainWindow || { group: "session", model: "", util: 0, resetsAt: null, window: 18000, rate: null }, root.now, modelData, root.cfg)
                  look: skin
                  compact: true
                  selected: modelData.id === root.selectedId
                  text: root.markOf(modelData.id) + " " + modelData.name + "  " + (mainWindow ? Math.round(mainPace.util) + "%" : "–")
                  onClicked: root.select(modelData.id)
                }
              }
            }

            // ---------- One card per window ----------
            Repeater {
              model: root.info.windows

              delegate: Kit.Section {
                id: card
                look: skin
                caption: Model.title(card.modelData, root.cfg)
                required property var modelData
                required property int index
                readonly property var p: Model.pace(modelData, root.now, root.info, root.cfg)
                readonly property color tone: root.levelText(p.level)
                readonly property color fillTone: root.levelFill(p.level)
                readonly property color pillBg: Qt.color(Contrast.over(String(root.levelColor(p.level)), 0.16, skin.background))
                readonly property color pillText: Qt.color(Contrast.ensure(String(root.levelColor(p.level)), String(pillBg), 4.5))

                width: column.width
                spacing: Style.space(8)

                // Status: a word and a shape as well as the colour.
                trailing: [
                  Rectangle {
                    anchors.verticalCenter: parent ? parent.verticalCenter : undefined
                    width: pillRow.implicitWidth + Style.space(16)
                    height: pillRow.implicitHeight + Style.space(6)
                    radius: height / 2
                    color: card.pillBg
                    border.width: 1
                    border.color: Util.alpha(card.pillText, 0.5)

                    Row {
                      id: pillRow
                      anchors.centerIn: parent
                      spacing: Style.space(6)

                      Text {
                        textFormat: Text.PlainText
                        text: card.p.status.glyph
                        color: card.pillText
                        font.family: root.fontFamily
                        font.pixelSize: skin.small
                        font.bold: true
                      }

                      Text {
                        textFormat: Text.PlainText
                        text: Model.statusText(card.p, root.cfg)
                        color: card.pillText
                        font.family: root.fontFamily
                        font.pixelSize: skin.small
                        font.bold: true
                      }
                    }
                  },
                  // As wide as "100%", so the pill beside it stays put.
                  Text {
                    anchors.verticalCenter: parent ? parent.verticalCenter : undefined
                    width: Math.max(implicitWidth, fullWidth.width + Style.space(6))
                    horizontalAlignment: Text.AlignRight
                    textFormat: Text.PlainText
                    text: Math.round(card.p.util) + "%"
                    color: card.tone
                    font.family: root.fontFamily
                    font.pixelSize: skin.body
                    font.bold: true
                    font.features: { "tnum": 1 }

                    TextMetrics { id: fullWidth; text: "100%"; font.family: root.fontFamily; font.pixelSize: skin.body; font.bold: true }
                  }
                ]

                Meter {
                  width: parent.width
                  barHeight: even(Style.space(8) * skin.textScale)
                  p: card.p
                  fill: card.fillTone
                  base: skin.ink
                  line: root.popupLine
                }

                // The verdict in one plain sentence (an idle window needs none: the pill says it).
                Kit.Steady { id: summaryHeld; value: summaryText.implicitHeight }

                Text {
                  textFormat: Text.PlainText
                  id: summaryText
                  visible: !card.p.open || card.p.level !== "idle"
                  width: parent.width
                  height: summaryHeld.size
                  wrapMode: Text.WordWrap
                  text: Model.summary(card.modelData, card.p, root.now, root.cfg)
                  color: skin.ink
                  font.family: root.fontFamily
                  font.pixelSize: skin.body
                  lineHeight: 1.15
                }

                Repeater {
                  model: Model.rows(card.modelData, card.p, root.now, root.cfg).filter(function(r) {
                    return root.details || r.key
                  })

                  // Label and value side by side when they fit, stacked when not;
                  // the value wraps rather than getting cut off.
                  delegate: Item {
                    id: row
                    required property var modelData
                    width: card.width - card.padding * 2
                    readonly property real gap: Style.space(12)
                    // 10% slack: TextMetrics measures without tabular figures.
                    readonly property bool side: labelWidth.width + valueWidth.width * 1.1 + gap <= width
                    // While the row is being laid out it looks stacked for a moment: not a height to hold.
                    property bool settled: false
                    onSideChanged: if (!settled) Qt.callLater(function() { rowHeld.size = rowHeld.value })
                    Timer { interval: 200; running: true; onTriggered: row.settled = true }
                    // Held while open: a value that ticks to a longer one does not shake the card.
                    implicitHeight: rowHeld.size

                    Kit.Steady {
                      id: rowHeld
                      value: row.side
                        ? Math.max(rowLabel.implicitHeight, rowValue.implicitHeight)
                        : rowLabel.implicitHeight + Style.space(2) + rowValue.implicitHeight
                    }

                    TextMetrics {
                      id: labelWidth
                      text: modelData.label
                      font.family: root.fontFamily
                      font.pixelSize: skin.small
                    }

                    TextMetrics {
                      id: valueWidth
                      text: modelData.value
                      font.family: root.fontFamily
                      font.pixelSize: skin.body
                      font.bold: modelData.strong
                    }

                    Text {
                      textFormat: Text.PlainText
                      id: rowLabel
                      x: 0
                      y: 0
                      text: modelData.label
                      color: skin.dim
                      font.family: root.fontFamily
                      font.pixelSize: skin.small
                    }

                    Text {
                      textFormat: Text.PlainText
                      id: rowValue
                      width: row.side ? row.width - labelWidth.width - row.gap : row.width
                      x: row.side ? row.width - width : 0
                      y: row.side ? 0 : rowLabel.implicitHeight + Style.space(2)
                      wrapMode: Text.WordWrap
                      horizontalAlignment: row.side ? Text.AlignRight : Text.AlignLeft
                      text: modelData.value
                      color: modelData.strong ? card.tone : skin.ink
                      font.family: root.fontFamily
                      font.pixelSize: skin.body
                      font.bold: modelData.strong
                      font.features: { "tnum": 1 }
                    }
                  }
                }
              }
            }

            // ---------- Pay-as-you-go past the plan (Claude) ----------
            Kit.Tile {
              readonly property var line: Model.extraLine(root.info, root.cfg)
              visible: line !== null
              width: parent.width
              look: skin
              caption: line ? line.title : ""
              value: line ? line.value : ""
              valueColor: line && line.reached ? root.levelText("red") : skin.ink
              fraction: line ? line.fraction : -1
              fill: line && line.reached ? root.levelFill("red") : skin.accentFill
              detail: line ? line.note : ""
            }

            // ---------- Legend: how to read the meter, with the details ----------
            Column {
              visible: root.details && root.info.windows.length > 0
              width: parent.width
              spacing: Style.space(8)

              PanelSeparator { width: parent.width }

              Flow {
                width: parent.width
                spacing: Style.space(16)

                Row {
                  spacing: Style.space(6)
                  Rectangle {
                    anchors.verticalCenter: parent.verticalCenter
                    width: Math.max(3, Style.space(3)); height: Style.space(14); radius: width / 2
                    color: skin.ink
                  }
                  Text {
                    textFormat: Text.PlainText
                    text: Strings.t(root.cfg.lang, "legendEven")
                    color: skin.dim
                    font.family: root.fontFamily
                    font.pixelSize: skin.small
                  }
                }

                Row {
                  spacing: Style.space(6)
                  Rectangle {
                    anchors.verticalCenter: parent.verticalCenter
                    width: Style.space(18); height: Style.space(8); radius: height / 2
                    color: Util.alpha(root.levelFill("green"), 0.32)
                    border.width: 1
                    border.color: root.popupLine
                  }
                  Text {
                    textFormat: Text.PlainText
                    text: Strings.t(root.cfg.lang, "legendForecast")
                    color: skin.dim
                    font.family: root.fontFamily
                    font.pixelSize: skin.small
                  }
                }

                Row {
                  // The shade is the 5-hour window's ceiling: no such window, no legend for it.
                  visible: Model.mainWindow(root.info) !== null && Model.mainWindow(root.info).group === "session"
                  spacing: Style.space(6)
                  Rectangle {
                    anchors.verticalCenter: parent.verticalCenter
                    width: Style.space(18); height: Style.space(8); radius: height / 2
                    color: Util.alpha(skin.ink, 0.28)
                    border.width: 1
                    border.color: root.popupLine
                  }
                  Text {
                    textFormat: Text.PlainText
                    text: Strings.t(root.cfg.lang, "legendShare")
                    color: skin.dim
                    font.family: root.fontFamily
                    font.pixelSize: skin.small
                  }
                }
              }

              Text {
                textFormat: Text.PlainText
                visible: root.details
                width: parent.width
                wrapMode: Text.WordWrap
                text: Model.footnote(root.cfg)
                color: skin.dim
                font.family: root.fontFamily
                font.pixelSize: skin.small
                lineHeight: 1.15
              }
            }

            Kit.ActionRow {
              width: parent.width

              Kit.ActionButton {
                look: skin
                iconText: "󰑐"
                text: Strings.t(root.cfg.lang, "refresh")
                primary: true
                onClicked: root.refresh(true)
              }
              Kit.ActionButton {
                visible: root.info.windows.length > 0
                look: skin
                sizeSamples: [Strings.t(root.cfg.lang, "hideDetails"), Strings.t(root.cfg.lang, "showDetails")]
                text: Strings.t(root.cfg.lang, root.details ? "hideDetails" : "showDetails")
                onClicked: root.details = !root.details
              }
            }

            // What the plan lacks and how fresh the data is: quiet, at the bottom.
            Text {
              visible: text !== ""
              width: parent.width
              wrapMode: Text.WordWrap
              textFormat: Text.PlainText
              text: Model.footerText(root.info, root.loaded, root.now, root.cfg)
              color: skin.dim
              font.family: root.fontFamily
              font.pixelSize: skin.small
              font.features: { "tnum": 1 }
            }

            Kit.Signature {
              width: parent.width
              look: skin
              widget: "ai limits"
                version: root.version
            }

            Text {
              textFormat: Text.PlainText
              visible: root.loaded && root.info.windows.length === 0
              width: parent.width
              wrapMode: Text.WordWrap
              text: root.providers.length === 0 ? Strings.t(root.cfg.lang, "noProviders") : Model.noLimitsText(root.info, root.cfg)
              color: skin.dim
              font.family: root.fontFamily
              font.pixelSize: skin.body
            }
          }
        }
      }
    }
  }
}
