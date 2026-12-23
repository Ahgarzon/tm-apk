import android.app.UiAutomation;
import android.os.Bundle;
import android.util.Base64;
import android.view.accessibility.AccessibilityNodeInfo;

/** Puts a whole sentence, with its accents, into the field where the visitor writes: a cable only types plain letters. */
final class Write {
    public static void main(String[] args) throws Exception {
        Object wrapper = Class.forName("com.android.uiautomator.core.UiAutomationShellWrapper")
                .getDeclaredConstructor().newInstance();
        wrapper.getClass().getMethod("connect").invoke(wrapper);
        UiAutomation phone = (UiAutomation) wrapper.getClass().getMethod("getUiAutomation").invoke(wrapper);
        Bundle words = new Bundle();
        words.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE,
                new String(Base64.decode(args[0], Base64.DEFAULT), "UTF-8"));
        boolean written = false;
        for (int i = 0; i < 20 && !written; i++) {
            AccessibilityNodeInfo field = field(phone.getRootInActiveWindow());
            written = field != null && field.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, words);
            Thread.sleep(500);
        }
        System.out.println(written ? "WRITTEN" : "NOTHING");
        System.out.flush();
        System.exit(0);
    }

    private static AccessibilityNodeInfo field(AccessibilityNodeInfo node) {
        if (node == null || node.isEditable()) return node;
        for (int i = 0; i < node.getChildCount(); i++) {
            AccessibilityNodeInfo found = field(node.getChild(i));
            if (found != null) return found;
        }
        return null;
    }
}
