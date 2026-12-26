package com.github.olddriverdoge.audiocpm;

import android.content.Context;
import org.tensorflow.lite.Interpreter;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.MappedByteBuffer;
import java.nio.channels.FileChannel;
import java.util.Locale;

/**
 * 本地 YAMNet TFLite 语义分析（离线，不联网）。
 *
 * Python 侧把全曲高密度抽样窗口解码成 16kHz 单声道 WAV，这里用 TensorFlow Lite
 * 逐 0.975s 帧推理，汇总 521 个 AudioSet 类别的均值/最大值，输出 JSON 给 Python
 * 存入 semantic_embeddings 缓存。模型随 APK assets 打包，约 4MB。
 */
public final class AudioCpmSemantic {
    private static final int SAMPLE_RATE = 16000;
    private static final int FRAME_SAMPLES = 15600;
    private static final int TAG_COUNT = 521;
    private static final int MAX_FRAMES = 120;

    private static Interpreter sInterp = null;
    private static MappedByteBuffer sModelBuffer = null;

    private AudioCpmSemantic() {}

    public static boolean available() {
        try {
            Context ctx = AudioCpmApp.get();
            if (ctx == null) return false;
            try (InputStream is = ctx.getAssets().open("yamnet.tflite")) {
                return is != null;
            }
        } catch (Throwable t) {
            return false;
        }
    }

    private static synchronized Interpreter interpreter() throws Exception {
        if (sInterp != null) return sInterp;
        Context ctx = AudioCpmApp.get();
        if (ctx == null) throw new IllegalStateException("no_context");
        File model = new File(ctx.getCacheDir(), "yamnet.tflite");
        // assets 中的模型只在首次/更新时复制到 cache；tflite 文件 4MB，直接映射 mmap。
        if (!model.isFile() || model.length() < 100000) {
            File tmp = new File(ctx.getCacheDir(), "yamnet.tflite.tmp");
            try (InputStream is = ctx.getAssets().open("yamnet.tflite");
                 FileOutputStream os = new FileOutputStream(tmp)) {
                byte[] buf = new byte[32768];
                int n;
                while ((n = is.read(buf)) > 0) os.write(buf, 0, n);
                os.flush();
            }
            if (model.exists()) model.delete();
            if (!tmp.renameTo(model)) {
                // 极少数文件系统 rename 失败时退回复制
                try (InputStream is = new FileInputStream(tmp);
                     FileOutputStream os = new FileOutputStream(model)) {
                    byte[] buf = new byte[32768];
                    int n;
                    while ((n = is.read(buf)) > 0) os.write(buf, 0, n);
                    os.flush();
                }
                tmp.delete();
            }
        }
        try (FileInputStream fis = new FileInputStream(model)) {
            FileChannel ch = fis.getChannel();
            sModelBuffer = ch.map(FileChannel.MapMode.READ_ONLY, 0, ch.size());
            sInterp = new Interpreter(sModelBuffer, new Interpreter.Options().setNumThreads(2));
        }
        return sInterp;
    }

    private static byte[] readAll(File file) throws Exception {
        try (FileInputStream in = new FileInputStream(file)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream((int) Math.max(1024, file.length()));
            byte[] buf = new byte[32768];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            return out.toByteArray();
        }
    }

    private static int findDataStart(byte[] bytes) {
        if (bytes.length < 12) return -1;
        int pos = 12;
        while (pos + 8 <= bytes.length) {
            boolean isData = bytes[pos] == 'd' && bytes[pos + 1] == 'a'
                    && bytes[pos + 2] == 't' && bytes[pos + 3] == 'a';
            int sz = (bytes[pos + 4] & 0xFF) | ((bytes[pos + 5] & 0xFF) << 8)
                    | ((bytes[pos + 6] & 0xFF) << 16) | ((bytes[pos + 7] & 0xFF) << 24);
            if (isData) return pos + 8;
            if (sz < 0) break;
            pos += 8 + sz + (sz & 1);
        }
        return -1;
    }

    private static String esc(String s) {
        if (s == null) return "";
        return s.replace("\\", "\\\\").replace("\"", "\\\"");
    }

    /**
     * 分析 Python 准备的 16kHz 单声道 16bit WAV。
     * @return JSON 状态；成功时完整 scores 写入 outPath，避免 JNI 回传大字符串。
     */
    public static String analyze(String wavPath, String outPath) {
        synchronized (AudioCpmSemantic.class) {
            try {
                byte[] all = readAll(new File(wavPath));
                int start = findDataStart(all);
                if (start < 0) return "{\"ok\":false,\"error\":\"bad_wav\"}";
                int nSamples = (all.length - start) / 2;
                if (nSamples <= 0) return "{\"ok\":false,\"error\":\"empty_audio\"}";
                int frames = Math.min(MAX_FRAMES, (int) Math.ceil(nSamples / (float) FRAME_SAMPLES));
                if (frames < 1) frames = 1;

                Interpreter interp = interpreter();
                float[] input = new float[FRAME_SAMPLES];
                float[][] output = new float[1][TAG_COUNT];
                double[] sum = new double[TAG_COUNT];
                float[] max = new float[TAG_COUNT];

                for (int fi = 0; fi < frames; fi++) {
                    int a = fi * FRAME_SAMPLES;
                    for (int i = 0; i < FRAME_SAMPLES; i++) {
                        int idx = a + i;
                        if (idx < nSamples) {
                            int p = start + idx * 2;
                            short v = (short) ((all[p] & 0xFF) | (all[p + 1] << 8));
                            input[i] = v / 32768.0f;
                        } else {
                            input[i] = 0.0f;
                        }
                    }
                    interp.run(input, output);
                    float[] row = output[0];
                    for (int k = 0; k < TAG_COUNT; k++) {
                        float v = row[k];
                        if (!Float.isFinite(v)) v = 0.0f;
                        sum[k] += v;
                        if (v > max[k]) max[k] = v;
                    }
                }

                StringBuilder sb = new StringBuilder(16384);
                sb.append("{\"ok\":true,\"frames\":").append(frames)
                        .append(",\"scores\":[");
                for (int k = 0; k < TAG_COUNT; k++) {
                    if (k > 0) sb.append(',');
                    sb.append(String.format(Locale.US, "%.5f", sum[k] / frames));
                }
                sb.append("],\"max_scores\":[");
                for (int k = 0; k < TAG_COUNT; k++) {
                    if (k > 0) sb.append(',');
                    sb.append(String.format(Locale.US, "%.5f", max[k]));
                }
                sb.append("]}");
                try (FileOutputStream os = new FileOutputStream(outPath)) {
                    os.write(sb.toString().getBytes("UTF-8"));
                }
                return "{\"ok\":true,\"frames\":" + frames + ",\"path\":\"" + esc(outPath) + "\"}";
            } catch (Throwable t) {
                return "{\"ok\":false,\"error\":\"" + esc(String.valueOf(t)) + "\"}";
            }
        }
    }
}
