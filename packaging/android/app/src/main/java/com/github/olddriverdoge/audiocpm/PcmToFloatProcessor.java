package com.github.olddriverdoge.audiocpm;

import androidx.media3.common.C;
import androidx.media3.common.audio.AudioProcessor.AudioFormat;
import androidx.media3.common.audio.BaseAudioProcessor;
import androidx.media3.common.util.UnstableApi;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;

/**
 * 24/32bit 整型 PCM → 32bit float。
 *
 * AAudio 只稳定支持 I16 与 FLOAT 两种格式（I24_PACKED/I32 需要 API 31+，
 * 且不少 ROM 的独占流会拒绝）。ExoPlayer 解码 24bit WAV/FLAC 时输出
 * ENCODING_PCM_24BIT，以前在 AaudioAudioSink 里被直接判为不可用，整首歌
 * 掉回共享混音——这就是“PCM 曲目走不了 HiFi”的根因。这里先转 float
 * 再交给 AAudio，独占链路保持开启，24bit 精度也不丢。
 */
@UnstableApi
public final class PcmToFloatProcessor extends BaseAudioProcessor {
    private int inputEncoding = C.ENCODING_PCM_16BIT;
    private boolean convert;

    @Override
    protected AudioFormat onConfigure(AudioFormat inputFormat) {
        inputEncoding = inputFormat.encoding;
        convert = inputEncoding == C.ENCODING_PCM_24BIT
                || inputEncoding == C.ENCODING_PCM_32BIT;
        if (!convert) return inputFormat;
        return new AudioFormat(inputFormat.sampleRate, inputFormat.channelCount,
                C.ENCODING_PCM_FLOAT);
    }

    @Override
    public void queueInput(ByteBuffer inputBuffer) {
        int size = inputBuffer.remaining();
        if (size <= 0) {
            replaceOutputBuffer(0).flip();
            return;
        }
        if (!convert) {
            ByteBuffer out = replaceOutputBuffer(size);
            out.put(inputBuffer);
            out.flip();
            inputBuffer.position(inputBuffer.limit());
            return;
        }
        int bytes = inputEncoding == C.ENCODING_PCM_24BIT ? 3 : 4;
        int samples = size / bytes;
        int outSize = samples * 4;
        ByteBuffer out = replaceOutputBuffer(outSize);
        out.order(ByteOrder.LITTLE_ENDIAN);
        ByteBuffer src = inputBuffer.duplicate();
        src.order(ByteOrder.LITTLE_ENDIAN);
        if (bytes == 3) {
            for (int i = 0; i < samples; i++) {
                int b0 = src.get() & 0xFF;
                int b1 = src.get() & 0xFF;
                int b2 = src.get();
                int v = (b2 << 16) | (b1 << 8) | b0;   // b2 带符号，高位自动扩展
                out.putFloat(v / 8388608.0f);
            }
        } else {
            for (int i = 0; i < samples; i++) {
                out.putFloat(src.getInt() / 2147483648.0f);
            }
        }
        out.flip();
        inputBuffer.position(inputBuffer.limit());
    }
}
