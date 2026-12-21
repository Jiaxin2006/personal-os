import SwiftUI
import AppKit

// Tiered, restrained weekly goal celebrations.
// Total work investment earns the grandest fireworks; frequency, category duration,
// and balanced range goals each have a distinct, quieter visual celebration.
enum CelebrationTier: Int, Comparable {
    case harmonyRings = 1     // duration_range: balanced jade rings & orbiting pearls
    case silkPetals = 2       // category minimum_duration: fluttering silk petals & gold leaf
    case constellation = 3    // frequency: linked constellation arc & rising lantern motes
    case fireworks = 4        // total-work-weekly: full multi-burst fireworks

    static func < (lhs: Self, rhs: Self) -> Bool { lhs.rawValue < rhs.rawValue }

    var duration: TimeInterval { self == .fireworks ? 4.4 : 3.2 }

    var icon: String {
        switch self {
        case .fireworks: return "sparkles"
        case .constellation: return "star.leadinghalf.filled"
        case .silkPetals: return "leaf.fill"
        case .harmonyRings: return "circle.hexagongrid.fill"
        }
    }
}

struct GoalCelebration: Identifiable, Equatable {
    let id = UUID()
    let goalID: String
    let goalName: String
    let weekStart: String
    let tier: CelebrationTier
    let accentColor: Color
    let headline: String
    let subtitle: String
    let isReplay: Bool
    let startedAt: Date
    let seed: UInt64

    static func == (lhs: GoalCelebration, rhs: GoalCelebration) -> Bool { lhs.id == rhs.id }
}

func isCelebratableGoal(_ goal: JSON) -> Bool {
    guard goal.string("status") == "met", goal.number("actual") > 0 else { return false }
    let kind = goal.string("kind")
    return kind == "minimum_duration" || kind == "frequency" || kind == "duration_range"
}

func celebrationTier(for goal: JSON, profileGoals: [JSON]) -> CelebrationTier {
    let id = goal.string("id")
    let kind = goal.string("kind")
    let profileGoal = profileGoals.first { $0.string("id") == id }
    let countsAsWork = profileGoal?.object("filter").flag("counts_as_work") ?? false
    if id == "total-work-weekly" || (kind == "minimum_duration" && countsAsWork) {
        return .fireworks
    }
    switch kind {
    case "frequency": return .constellation
    case "duration_range": return .harmonyRings
    default: return .silkPetals
    }
}

func celebrationAccent(for goal: JSON, profileGoals: [JSON], tier: CelebrationTier) -> Color {
    if tier == .fireworks { return Color(nsColor: NSColor(srgbRed: 0.87, green: 0.67, blue: 0.25, alpha: 1)) }
    if let profileGoal = profileGoals.first(where: { $0.string("id") == goal.string("id") }),
       let ids = profileGoal.object("filter")["category_ids"] as? [String],
       let first = ids.first {
        return Theme.category(first)
    }
    return Theme.met
}

func makeGoalCelebration(goal: JSON, weekStart: String, profileGoals: [JSON], isReplay: Bool) -> GoalCelebration {
    let tier = celebrationTier(for: goal, profileGoals: profileGoals)
    let name = goal.string("name")
    let accent = celebrationAccent(for: goal, profileGoals: profileGoals, tier: tier)
    let headline: String
    let subtitle: String
    switch tier {
    case .fireworks:
        let over = goal.number("actual") - goal.number("target")
        headline = String(localized: "本周总工作投入已达成")
        subtitle = over >= 60
            ? String(localized: "已超额 \(duration(over))，每一段专注都算数。")
            : String(localized: "踏实走完这一周，给努力放一场烟花。")
    case .constellation:
        let extra = boundedNonnegativeInt(goal.number("actual") - goal.number("target"))
        headline = String(localized: "「\(name)」已达标")
        subtitle = extra > 0
            ? String(localized: "已多坚持 \(extra) 天，连日积累自有回响。")
            : String(localized: "连日积累，自有回响。")
    case .silkPetals:
        let over = goal.number("actual") - goal.number("target")
        headline = String(localized: "「\(name)」已达标")
        subtitle = over >= 60
            ? String(localized: "已超额 \(duration(over))，深度投入恰逢其时。")
            : String(localized: "深度投入，恰逢其时。")
    case .harmonyRings:
        headline = String(localized: "「\(name)」恰在目标区间")
        subtitle = String(localized: "张弛有度，节奏正好。")
    }
    let seed = UInt64(bitPattern: Int64(Date().timeIntervalSinceReferenceDate * 1000)) ^ UInt64(name.hashValue & 0xFFFF)
    return GoalCelebration(goalID: goal.string("id"), goalName: name, weekStart: weekStart,
                           tier: tier, accentColor: accent, headline: headline, subtitle: subtitle,
                           isReplay: isReplay, startedAt: Date(), seed: seed)
}

// Persists celebrated (weekStart, goalID) pairs so polling refreshes never spam animations.
final class CelebrationStore {
    private let defaults: UserDefaults
    private let storageKey = "PersonalOS.celebratedWeeklyGoals.v1"
    private let maxEntries = 200

    init(defaults: UserDefaults = .standard) { self.defaults = defaults }

    private func entryKey(weekStart: String, goalID: String) -> String { "\(weekStart)|\(goalID)" }

    func hasCelebrated(weekStart: String, goalID: String) -> Bool {
        let items = defaults.stringArray(forKey: storageKey) ?? []
        return items.contains(entryKey(weekStart: weekStart, goalID: goalID))
    }

    func markCelebrated(weekStart: String, goalIDs: [String]) {
        guard !weekStart.isEmpty, !goalIDs.isEmpty else { return }
        var items = defaults.stringArray(forKey: storageKey) ?? []
        var existing = Set(items)
        var changed = false
        for id in goalIDs {
            let key = entryKey(weekStart: weekStart, goalID: id)
            if existing.insert(key).inserted {
                items.append(key)
                changed = true
            }
        }
        if changed {
            if items.count > maxEntries { items = Array(items.suffix(maxEntries)) }
            defaults.set(items, forKey: storageKey)
        }
    }
}

// MARK: - Deterministic Pseudo-Random Helper

private struct SeededRNG {
    private var state: UInt64
    init(seed: UInt64) { self.state = seed == 0 ? 0x9E3779B97F4A7C15 : seed }
    mutating func next() -> Double {
        state = state &* 6364136223846793005 &+ 1442695040888963407
        let value = (state >> 11) & 0x1FFFFFFFFFFFFF
        return Double(value) / Double(0x20000000000000)
    }
    mutating func range(_ low: Double, _ high: Double) -> Double { low + (high - low) * next() }
}

// MARK: - Celebration Overlay View

struct CelebrationOverlay: View {
    let celebration: GoalCelebration
    let onDismiss: () -> Void
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        ZStack(alignment: .top) {
            if !reduceMotion {
                TimelineView(.animation) { timeline in
                    let elapsed = max(0, timeline.date.timeIntervalSince(celebration.startedAt))
                    Canvas { context, size in
                        switch celebration.tier {
                        case .fireworks:
                            drawFireworks(context: &context, size: size, elapsed: elapsed,
                                          duration: celebration.tier.duration, dark: colorScheme == .dark, seed: celebration.seed)
                        case .constellation:
                            drawConstellation(context: &context, size: size, elapsed: elapsed,
                                              duration: celebration.tier.duration, accent: celebration.accentColor,
                                              dark: colorScheme == .dark, seed: celebration.seed)
                        case .silkPetals:
                            drawSilkPetals(context: &context, size: size, elapsed: elapsed,
                                           duration: celebration.tier.duration, accent: celebration.accentColor,
                                           dark: colorScheme == .dark, seed: celebration.seed)
                        case .harmonyRings:
                            drawHarmonyRings(context: &context, size: size, elapsed: elapsed,
                                             duration: celebration.tier.duration, accent: celebration.accentColor,
                                             dark: colorScheme == .dark, seed: celebration.seed)
                        }
                    }
                }
                .ignoresSafeArea()
                .allowsHitTesting(false)
            }

            CelebrationBanner(celebration: celebration, onDismiss: onDismiss)
                .padding(.top, 20)
                .transition(.move(edge: .top).combined(with: .opacity))
        }
    }
}

private struct CelebrationBanner: View {
    let celebration: GoalCelebration
    let onDismiss: () -> Void
    var body: some View {
        Button(action: onDismiss) {
            HStack(spacing: 12) {
                Image(systemName: celebration.tier.icon)
                    .font(.system(size: 14, weight: .semibold))
                    .foregroundStyle(celebration.accentColor)
                    .frame(width: 32, height: 32)
                    .background(celebration.accentColor.opacity(0.14), in: Circle())
                VStack(alignment: .leading, spacing: 2) {
                    Text(celebration.headline)
                        .font(Theme.serif(15, weight: .bold))
                        .foregroundStyle(Theme.ink)
                    Text(celebration.subtitle)
                        .font(.caption)
                        .foregroundStyle(Theme.muted)
                }
                Image(systemName: "xmark")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(Theme.muted.opacity(0.8))
                    .padding(.leading, 6)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 11)
            .background(Theme.card.opacity(0.95), in: Capsule())
            .overlay(Capsule().stroke(celebration.accentColor.opacity(0.32), lineWidth: 1))
            .shadow(color: .black.opacity(0.14), radius: 16, y: 6)
        }
        .buttonStyle(.plain)
        .help("点击收起")
    }
}

// MARK: - Tier 4: Grand Fireworks (总工作投入达成)

private struct FireworkShell {
    let launchTime: Double
    let ascentDuration: Double
    let startX: Double
    let apexX: Double
    let apexY: Double
    let primaryColor: Color
    let secondaryColor: Color
    let sparkCount: Int
    let doubleRing: Bool
    let shellSeed: UInt64
}

private func fireworkShells(dark: Bool, seed: UInt64) -> [FireworkShell] {
    let gold = dark ? Color(red: 0.98, green: 0.80, blue: 0.38) : Color(red: 0.86, green: 0.58, blue: 0.14)
    let indigo = dark ? Color(red: 0.62, green: 0.60, blue: 1.0) : Color(red: 0.34, green: 0.31, blue: 0.82)
    let vermilion = dark ? Color(red: 0.96, green: 0.45, blue: 0.46) : Color(red: 0.82, green: 0.27, blue: 0.32)
    let jade = dark ? Color(red: 0.45, green: 0.86, blue: 0.68) : Color(red: 0.22, green: 0.62, blue: 0.46)
    let pearl = dark ? Color(red: 1.0, green: 0.98, blue: 0.92) : Color(red: 0.96, green: 0.82, blue: 0.44)

    return [
        FireworkShell(launchTime: 0.00, ascentDuration: 0.52, startX: 0.26, apexX: 0.24, apexY: 0.34,
                      primaryColor: gold, secondaryColor: pearl, sparkCount: 44, doubleRing: false, shellSeed: seed ^ 0x11),
        FireworkShell(launchTime: 0.32, ascentDuration: 0.54, startX: 0.74, apexX: 0.76, apexY: 0.30,
                      primaryColor: indigo, secondaryColor: gold, sparkCount: 46, doubleRing: false, shellSeed: seed ^ 0x22),
        FireworkShell(launchTime: 0.68, ascentDuration: 0.56, startX: 0.50, apexX: 0.50, apexY: 0.24,
                      primaryColor: gold, secondaryColor: vermilion, sparkCount: 58, doubleRing: true, shellSeed: seed ^ 0x33),
        FireworkShell(launchTime: 1.15, ascentDuration: 0.50, startX: 0.34, apexX: 0.32, apexY: 0.40,
                      primaryColor: jade, secondaryColor: pearl, sparkCount: 42, doubleRing: false, shellSeed: seed ^ 0x44),
        FireworkShell(launchTime: 1.52, ascentDuration: 0.52, startX: 0.66, apexX: 0.68, apexY: 0.38,
                      primaryColor: vermilion, secondaryColor: gold, sparkCount: 44, doubleRing: false, shellSeed: seed ^ 0x55),
        FireworkShell(launchTime: 1.95, ascentDuration: 0.58, startX: 0.48, apexX: 0.51, apexY: 0.26,
                      primaryColor: gold, secondaryColor: indigo, sparkCount: 62, doubleRing: true, shellSeed: seed ^ 0x66),
    ]
}

private func drawFireworks(context: inout GraphicsContext, size: CGSize, elapsed: Double, duration: Double, dark: Bool, seed: UInt64) {
    let globalFadeIn = min(1.0, elapsed / 0.25)
    let globalFadeOut = min(1.0, max(0.0, (duration - elapsed) / 0.75))
    let veilOpacity = (dark ? 0.22 : 0.10) * globalFadeIn * globalFadeOut
    if veilOpacity > 0.002 {
        let veilColor = dark ? Color.black.opacity(veilOpacity) : Color(red: 0.12, green: 0.10, blue: 0.18).opacity(veilOpacity)
        context.fill(Path(CGRect(origin: .zero, size: size)), with: .color(veilColor))
    }

    let shells = fireworkShells(dark: dark, seed: seed)
    let minDim = min(size.width, size.height)

    for shell in shells {
        let local = elapsed - shell.launchTime
        guard local >= 0 else { continue }

        let startPt = CGPoint(x: size.width * shell.startX, y: size.height * 1.02)
        let apexPt = CGPoint(x: size.width * shell.apexX, y: size.height * shell.apexY)

        if local < shell.ascentDuration {
            // Phase A: Ascending mortar rocket with glowing ember trail
            let p = local / shell.ascentDuration
            let ease = 1.0 - pow(1.0 - p, 2.2)
            let head = CGPoint(
                x: startPt.x + (apexPt.x - startPt.x) * p,
                y: startPt.y + (apexPt.y - startPt.y) * ease
            )
            let trailSteps = 9
            for step in 0..<trailSteps {
                let tp = max(0, p - Double(step) * 0.025)
                let te = 1.0 - pow(1.0 - tp, 2.2)
                let pt = CGPoint(
                    x: startPt.x + (apexPt.x - startPt.x) * tp,
                    y: startPt.y + (apexPt.y - startPt.y) * te
                )
                let frac = 1.0 - Double(step) / Double(trailSteps)
                let radius = 1.2 + 2.4 * frac
                let rect = CGRect(x: pt.x - radius, y: pt.y - radius, width: radius * 2, height: radius * 2)
                context.fill(Path(ellipseIn: rect), with: .color(shell.primaryColor.opacity(0.85 * frac * globalFadeOut)))
            }
            let glow = CGRect(x: head.x - 8, y: head.y - 8, width: 16, height: 16)
            context.fill(Path(ellipseIn: glow), with: .color(shell.primaryColor.opacity(0.28 * globalFadeOut)))
        } else {
            // Phase B: Spherical / Chrysanthemum burst with drag, gravity, and crackle
            let dt = local - shell.ascentDuration
            let burstLife = 1.95
            guard dt < burstLife else { continue }
            let lifeFrac = dt / burstLife

            // Initial flash halo at apex
            if dt < 0.36 {
                let flashFrac = 1.0 - dt / 0.36
                let haloR = minDim * (0.04 + 0.12 * (1.0 - flashFrac))
                let haloRect = CGRect(x: apexPt.x - haloR, y: apexPt.y - haloR, width: haloR * 2, height: haloR * 2)
                context.fill(Path(ellipseIn: haloRect), with: .color(shell.primaryColor.opacity(0.22 * flashFrac * flashFrac * globalFadeOut)))
            }

            var rng = SeededRNG(seed: shell.shellSeed)
            let drag = 1.65
            let gravity = minDim * 0.24

            for i in 0..<shell.sparkCount {
                let isInner = shell.doubleRing && (i % 3 == 0)
                let baseAngle = (Double(i) / Double(shell.sparkCount)) * .pi * 2.0 + rng.range(-0.08, 0.08)
                let speedBase = isInner ? rng.range(0.14, 0.24) : rng.range(0.26, 0.44)
                let speed = minDim * speedBase
                let vx = cos(baseAngle) * speed
                let vy = sin(baseAngle) * speed
                let color = (i % 4 == 0 || isInner) ? shell.secondaryColor : shell.primaryColor
                let sparkSize = isInner ? rng.range(1.6, 2.5) : rng.range(2.0, 3.2)
                let phase = rng.range(0, 6.28)

                func pos(at t: Double) -> CGPoint {
                    let decay = (1.0 - exp(-drag * t)) / drag
                    return CGPoint(
                        x: apexPt.x + vx * decay,
                        y: apexPt.y + vy * decay + 0.5 * gravity * t * t
                    )
                }

                let current = pos(at: dt)
                let tailT = max(0, dt - 0.075)
                let previous = pos(at: tailT)

                let fade = pow(max(0, 1.0 - lifeFrac), 1.45) * globalFadeOut
                let crackle = dt > 0.85 ? (0.65 + 0.35 * sin(dt * 34.0 + phase)) : 1.0
                let alpha = fade * crackle
                guard alpha > 0.02 else { continue }

                var streak = Path()
                streak.move(to: previous)
                streak.addLine(to: current)
                context.stroke(streak, with: .color(color.opacity(alpha * 0.72)),
                               style: StrokeStyle(lineWidth: sparkSize * 0.85, lineCap: .round))

                let tipRect = CGRect(x: current.x - sparkSize * 0.65, y: current.y - sparkSize * 0.65,
                                     width: sparkSize * 1.3, height: sparkSize * 1.3)
                context.fill(Path(ellipseIn: tipRect), with: .color(color.opacity(min(1, alpha * 1.15))))
            }
        }
    }
}

// MARK: - Tier 3: Constellation & Lantern Motes (达标天数 / 节奏目标)

private func drawConstellation(context: inout GraphicsContext, size: CGSize, elapsed: Double, duration: Double, accent: Color, dark: Bool, seed: UInt64) {
    let fadeOut = min(1.0, max(0.0, (duration - elapsed) / 0.75))
    let gold = dark ? Color(red: 0.96, green: 0.82, blue: 0.44) : Color(red: 0.82, green: 0.60, blue: 0.18)

    // 7 linked star nodes along a graceful upper-middle arc
    let nodeCount = 7
    var nodes: [CGPoint] = []
    for i in 0..<nodeCount {
        let t = Double(i) / Double(nodeCount - 1)
        let x = size.width * (0.20 + 0.60 * t)
        let y = size.height * (0.34 - 0.09 * sin(t * .pi) + 0.025 * cos(t * .pi * 2.5))
        nodes.append(CGPoint(x: x, y: y))
    }

    // Draw connecting constellation lines progressively
    for i in 0..<(nodeCount - 1) {
        let segStart = Double(i) * 0.15
        let segProgress = min(1.0, max(0.0, (elapsed - segStart) / 0.28))
        guard segProgress > 0 else { continue }
        let a = nodes[i], b = nodes[i + 1]
        let mid = CGPoint(x: a.x + (b.x - a.x) * segProgress, y: a.y + (b.y - a.y) * segProgress)
        var line = Path()
        line.move(to: a)
        line.addLine(to: mid)
        context.stroke(line, with: .color(accent.opacity(0.45 * fadeOut)),
                       style: StrokeStyle(lineWidth: 1.5, lineCap: .round))
    }

    // Draw star nodes + concentric ripples
    for (i, pt) in nodes.enumerated() {
        let appear = Double(i) * 0.14
        let local = elapsed - appear
        guard local > 0 else { continue }
        let pop = min(1.0, local / 0.22)
        let ripple = min(1.0, local / 0.95)
        if ripple < 1.0 {
            let r = 6.0 + 28.0 * ripple
            let rect = CGRect(x: pt.x - r, y: pt.y - r, width: r * 2, height: r * 2)
            context.stroke(Path(ellipseIn: rect),
                           with: .color(gold.opacity((1.0 - ripple) * 0.55 * fadeOut)), lineWidth: 1.2)
        }
        let haloR = 10.0 * pop
        let halo = CGRect(x: pt.x - haloR, y: pt.y - haloR, width: haloR * 2, height: haloR * 2)
        context.fill(Path(ellipseIn: halo), with: .color(gold.opacity(0.22 * fadeOut)))
        let coreR = 3.8 * pop
        let core = CGRect(x: pt.x - coreR, y: pt.y - coreR, width: coreR * 2, height: coreR * 2)
        context.fill(Path(ellipseIn: core), with: .color((i % 2 == 0 ? gold : accent).opacity(0.95 * fadeOut)))
    }

    // Rising lantern motes
    var rng = SeededRNG(seed: seed ^ 0xA55A)
    for i in 0..<28 {
        let baseX = rng.range(0.14, 0.86) * size.width
        let startY = rng.range(0.42, 0.82) * size.height
        let riseSpeed = rng.range(24, 58)
        let delay = rng.range(0.0, 0.7)
        let local = elapsed - delay
        guard local > 0 else { continue }
        let sway = sin(local * rng.range(1.6, 3.0) + rng.range(0, 6.28)) * 16.0
        let pt = CGPoint(x: baseX + sway, y: startY - local * riseSpeed)
        let alpha = min(1.0, local / 0.35) * fadeOut * rng.range(0.45, 0.85)
        let r = rng.range(1.8, 3.6)
        let rect = CGRect(x: pt.x - r, y: pt.y - r, width: r * 2, height: r * 2)
        context.fill(Path(ellipseIn: rect), with: .color((i % 3 == 0 ? accent : gold).opacity(alpha)))
    }
}

// MARK: - Tier 2: Silk Petals & Gold Leaf (分类专注时长目标)

private func drawSilkPetals(context: inout GraphicsContext, size: CGSize, elapsed: Double, duration: Double, accent: Color, dark: Bool, seed: UInt64) {
    let fadeOut = min(1.0, max(0.0, (duration - elapsed) / 0.8))
    let gold = dark ? Color(red: 0.95, green: 0.80, blue: 0.45) : Color(red: 0.84, green: 0.62, blue: 0.22)
    let ivory = dark ? Color(red: 0.95, green: 0.93, blue: 0.88) : Color(red: 0.98, green: 0.94, blue: 0.86)

    var rng = SeededRNG(seed: seed ^ 0x5C31)
    for i in 0..<38 {
        let delay = rng.range(0.0, 0.75)
        let local = elapsed - delay
        guard local > 0 else { continue }

        let startX = rng.range(0.12, 0.88) * size.width
        let startY = rng.range(0.06, 0.26) * size.height
        let fallSpeed = rng.range(55, 115)
        let swayAmp = rng.range(18, 46)
        let swayFreq = rng.range(1.4, 2.8)
        let phase = rng.range(0, 6.28)
        let rotSpeed = rng.range(-2.2, 2.2)

        let x = startX + sin(local * swayFreq + phase) * swayAmp
        let y = startY + local * fallSpeed
        guard y < size.height + 20 else { continue }

        let fadeIn = min(1.0, local / 0.25)
        let alpha = fadeIn * fadeOut * rng.range(0.65, 0.92)
        let isGoldFleck = (i % 4 == 0)
        let color = isGoldFleck ? gold : (i % 5 == 0 ? ivory : accent)
        let w = isGoldFleck ? rng.range(4.0, 6.5) : rng.range(8.0, 13.0)
        let h = isGoldFleck ? w : w * (0.42 + 0.28 * abs(cos(local * 3.1 + phase)))

        var ctx = context
        ctx.translateBy(x: x, y: y)
        ctx.rotate(by: Angle(radians: local * rotSpeed + phase))
        if isGoldFleck {
            var diamond = Path()
            diamond.move(to: CGPoint(x: 0, y: -h * 0.6))
            diamond.addLine(to: CGPoint(x: w * 0.5, y: 0))
            diamond.addLine(to: CGPoint(x: 0, y: h * 0.6))
            diamond.addLine(to: CGPoint(x: -w * 0.5, y: 0))
            diamond.closeSubpath()
            ctx.fill(diamond, with: .color(color.opacity(alpha)))
        } else {
            let rect = CGRect(x: -w / 2, y: -h / 2, width: w, height: h)
            ctx.fill(Path(ellipseIn: rect), with: .color(color.opacity(alpha)))
        }
    }
}

// MARK: - Tier 1: Jade Harmony Rings (建议投入范围目标)

private func drawHarmonyRings(context: inout GraphicsContext, size: CGSize, elapsed: Double, duration: Double, accent: Color, dark: Bool, seed: UInt64) {
    let fadeOut = min(1.0, max(0.0, (duration - elapsed) / 0.75))
    let center = CGPoint(x: size.width * 0.5, y: size.height * 0.34)
    let maxRadius = min(size.width, size.height) * 0.28
    let gold = dark ? Color(red: 0.94, green: 0.80, blue: 0.46) : Color(red: 0.80, green: 0.60, blue: 0.22)

    for ring in 0..<4 {
        let local = elapsed - Double(ring) * 0.24
        guard local > 0 else { continue }
        let p = min(1.0, local / 1.85)
        let ease = 1.0 - pow(1.0 - p, 2.6)
        let r = maxRadius * (0.20 + 0.85 * ease)
        let alpha = (1.0 - p * 0.78) * 0.52 * fadeOut
        let color = ring % 2 == 0 ? accent : gold
        let rect = CGRect(x: center.x - r, y: center.y - r, width: r * 2, height: r * 2)
        context.stroke(Path(ellipseIn: rect), with: .color(color.opacity(alpha)), lineWidth: 2.0 - 0.3 * Double(ring))
    }

    var rng = SeededRNG(seed: seed ^ 0x7711)
    for i in 0..<18 {
        let orbitR = maxRadius * rng.range(0.32, 0.92)
        let angle0 = (Double(i) / 18.0) * .pi * 2.0
        let speed = (i % 2 == 0 ? 1.0 : -1.0) * rng.range(0.45, 0.95)
        let angle = angle0 + elapsed * speed
        let expand = min(1.0, elapsed / 0.65)
        let pt = CGPoint(x: center.x + cos(angle) * orbitR * expand, y: center.y + sin(angle) * orbitR * expand)
        let alpha = min(1.0, elapsed / 0.3) * fadeOut * 0.82
        let dotR = rng.range(2.0, 3.6)
        let rect = CGRect(x: pt.x - dotR, y: pt.y - dotR, width: dotR * 2, height: dotR * 2)
        context.fill(Path(ellipseIn: rect), with: .color((i % 2 == 0 ? gold : accent).opacity(alpha)))
    }
}
