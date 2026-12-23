import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.UiAutomation;
import android.graphics.Rect;
import android.os.Build;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.util.HashSet;
import java.util.Set;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * What can be read and touched on a test emulator now: a line in, a line of JSON out.
 * `uiautomator dump` waits for a still screen, and Boro and the map never stand still.
 */
final class Look {
    private static final int MOST = 1500, DEEPEST = 60;

    public static void main(String[] args) throws Exception {
        // The door that `uiautomator dump` itself uses: only the shell of the phone may open it.
        Object wrapper = Class.forName("com.android.uiautomator.core.UiAutomationShellWrapper")
                .getDeclaredConstructor().newInstance();
        wrapper.getClass().getMethod("connect").invoke(wrapper);
        UiAutomation phone = (UiAutomation) wrapper.getClass().getMethod("getUiAutomation").invoke(wrapper);
        BufferedReader orders = new BufferedReader(new InputStreamReader(System.in));
        while (orders.readLine() != null) {
            JSONArray rows = new JSONArray();
            try {
                AccessibilityServiceInfo info = phone.getServiceInfo();
                info.flags |= AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS
                        | AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS;
                phone.setServiceInfo(info); // also forgets what was read before
                Set<AccessibilityNodeInfo> seen = new HashSet<>();
                for (AccessibilityWindowInfo window : phone.getWindows()) read(window.getRoot(), window.getType(), rows, seen, 0);
                if (rows.length() == 0) read(phone.getRootInActiveWindow(), 1, rows, seen, 0);
            } catch (RuntimeException changing) {
                rows = new JSONArray();
            }
            System.out.println(rows);
            System.out.flush();
        }
        System.exit(0);
    }

    /** Up to Android 9 the map says that it is inside itself, without end. */
    private static void read(AccessibilityNodeInfo node, int window, JSONArray rows, Set<AccessibilityNodeInfo> seen,
            int depth) throws Exception {
        if (node == null || rows.length() >= MOST || depth > DEEPEST || !seen.add(node)) return;
        Rect box = new Rect();
        node.getBoundsInScreen(box);
        if (node.isVisibleToUser() && box.width() > 0 && box.height() > 0) {
            JSONObject row = new JSONObject();
            row.put("window", window);
            row.put("kind", text(node.getClassName()).replaceAll(".*\\.", ""));
            row.put("package", text(node.getPackageName()));
            row.put("id", text(node.getViewIdResourceName()));
            row.put("text", text(node.getText()));
            row.put("about", text(node.getContentDescription()));
            row.put("hint", Build.VERSION.SDK_INT >= 26 ? text(node.getHintText()) : "");
            row.put("tip", Build.VERSION.SDK_INT >= 28 ? text(node.getTooltipText()) : "");
            row.put("enabled", node.isEnabled());
            row.put("checked", node.isChecked());
            row.put("touch", node.isClickable());
            row.put("box", new JSONArray(new int[] {box.left, box.top, box.right, box.bottom}));
            rows.put(row);
        }
        for (int i = 0; i < node.getChildCount(); i++) read(node.getChild(i), window, rows, seen, depth + 1);
    }

    private static String text(CharSequence value) {
        return value == null ? "" : value.toString();
    }
}
