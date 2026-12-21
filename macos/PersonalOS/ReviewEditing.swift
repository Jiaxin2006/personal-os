import AppKit
import SwiftUI

struct WeeklyReviewDraft {
    private(set) var week = ""
    // Keep one readable review for existing clients, backups and history.
    private static let prefix = "【科研进展】" // l10n: keep
    var research = ""
    var notes = ""
    var text: String {
        research.isEmpty ? notes : Self.prefix + research + "\n\n" + notes
    }
    private var savedText = ""
    private var snapshotText = ""

    var isDirty: Bool { text != savedText }

    mutating func sync(week: String, text: String) {
        guard !isDirty, self.week != week || snapshotText != text else { return }
        load(week: week, text: text)
    }

    mutating func load(week: String, text: String) {
        self.week = week
        research = ""
        notes = text
        if text.hasPrefix(Self.prefix), let split = text.range(of: "\n\n") {
            let line = text[..<split.lowerBound].dropFirst(Self.prefix.count)
            if !line.isEmpty && !line.contains(where: { $0.isNewline }) {
                research = String(line)
                notes = String(text[split.upperBound...])
            }
        }
        savedText = text
        snapshotText = text
    }

    mutating func didSave(week: String, text: String) {
        guard self.week == week else { return }
        // A refresh may still show the previous saved text, and the user may have kept typing.
        savedText = text
    }
}

struct ReviewTextEditor: NSViewRepresentable {
    @Binding var text: String
    @Environment(\.isEnabled) private var isEnabled
    let label: String

    func makeCoordinator() -> Coordinator { Coordinator(text: $text) }

    func makeNSView(context: Context) -> NSScrollView {
        let scrollView = NSScrollView()
        scrollView.hasVerticalScroller = true
        scrollView.drawsBackground = false

        let editor = InputTextView(frame: scrollView.contentView.bounds)
        editor.autoresizingMask = [.width]
        editor.isVerticallyResizable = true
        editor.isHorizontallyResizable = false
        editor.textContainer?.widthTracksTextView = true
        editor.drawsBackground = false
        editor.isRichText = false
        editor.allowsUndo = true
        editor.font = .systemFont(ofSize: NSFont.systemFontSize)
        editor.setAccessibilityLabel(label)
        editor.string = text
        editor.delegate = context.coordinator
        editor.onUnmark = { [weak coordinator = context.coordinator] editor in
            coordinator?.publish(editor)
        }
        scrollView.documentView = editor
        return scrollView
    }

    func updateNSView(_ scrollView: NSScrollView, context: Context) {
        guard let editor = scrollView.documentView as? NSTextView else { return }
        if editor.isEditable != isEnabled { editor.isEditable = isEnabled }
        context.coordinator.update(text: $text, editor: editor)
    }

    private final class InputTextView: NSTextView {
        var onUnmark: ((NSTextView) -> Void)?

        override func unmarkText() {
            super.unmarkText()
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.onUnmark?(self)
            }
        }
    }

    final class Coordinator: NSObject, NSTextViewDelegate {
        private var text: Binding<String>
        private var synchronizedText: String

        init(text: Binding<String>) {
            self.text = text
            synchronizedText = text.wrappedValue
        }

        func update(text: Binding<String>, editor: NSTextView) {
            self.text = text
            let value = text.wrappedValue
            // A SwiftUI redraw must leave the native editor's marked text and caret alone.
            guard value != synchronizedText, !editor.hasMarkedText() else { return }
            synchronizedText = value
            if editor.string != value { editor.string = value }
        }

        func textDidChange(_ notification: Notification) {
            guard let editor = notification.object as? NSTextView else { return }
            publish(editor)
        }

        fileprivate func publish(_ editor: NSTextView) {
            guard !editor.hasMarkedText(), editor.string != synchronizedText else { return }
            synchronizedText = editor.string
            text.wrappedValue = editor.string
        }
    }
}
