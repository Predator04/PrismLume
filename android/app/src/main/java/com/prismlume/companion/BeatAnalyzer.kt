package com.prismlume.companion

import android.content.Context
import android.media.AudioFormat
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import android.net.Uri
import java.nio.ByteOrder
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/** A song's beat map: when each beat lands, and how loud each half second is (0..1). */
data class BeatMap(val durationS: Double, val beats: List<Double>, val energy: List<Double>, val stepS: Double = 0.5)

/**
 * Works out a song's beats before it plays: decodes the audio on the phone, follows the bass
 * (kick drum) and marks a beat wherever it jumps well above its recent level — the same rule
 * PrismLume uses for live Music Sync on the PC.
 */
object BeatAnalyzer {
    fun analyze(ctx: Context, uri: Uri, onProgress: (Float) -> Unit = {}): BeatMap {
        val ex = MediaExtractor()
        ex.setDataSource(ctx, uri, null)
        val track = (0 until ex.trackCount).firstOrNull {
            ex.getTrackFormat(it).getString(MediaFormat.KEY_MIME)?.startsWith("audio/") == true
        } ?: throw IllegalArgumentException("That file has no audio")
        ex.selectTrack(track)
        val fmt = ex.getTrackFormat(track)
        val mime = fmt.getString(MediaFormat.KEY_MIME)!!
        val durationUs = if (fmt.containsKey(MediaFormat.KEY_DURATION)) fmt.getLong(MediaFormat.KEY_DURATION) else 0L
        var rate = fmt.getInteger(MediaFormat.KEY_SAMPLE_RATE)
        var channels = fmt.getInteger(MediaFormat.KEY_CHANNEL_COUNT)

        val codec = MediaCodec.createDecoderByType(mime)
        codec.configure(fmt, null, null, 0)
        codec.start()

        // analysis state: ~23 ms blocks of mono samples
        val block = 1024
        val buf = FloatArray(block)
        var fill = 0
        var lp = 0.0                                // one-pole low-pass ≈150 Hz: the kick drum
        var lpA = 0.0
        val beats = ArrayList<Double>()
        val blockLevels = ArrayList<Double>()
        val bassHist = ArrayDeque<Double>()
        var blocks = 0L
        var lastBeat = -9.0
        var bassPeak = 1e-6

        fun analyzeBlock() {
            var sumSq = 0.0
            var bassSq = 0.0
            for (i in 0 until block) {
                val x = buf[i].toDouble()
                lp += lpA * (x - lp)
                sumSq += x * x
                bassSq += lp * lp
            }
            val rms = sqrt(sumSq / block)
            val bass = sqrt(bassSq / block)
            val t = blocks * block.toDouble() / rate
            bassPeak = max(bass, bassPeak * 0.9995)
            val avg = if (bassHist.isEmpty()) bass else bassHist.average()
            bassHist.addLast(bass)
            if (bassHist.size > (rate / block)) bassHist.removeFirst()           // ~1 s history
            if (rms > 0.003 && bass > avg * 1.45 && bass / bassPeak > 0.35 && t - lastBeat > 0.27) {
                beats.add(t)
                lastBeat = t
            }
            blockLevels.add(rms)
            blocks++
        }

        var floatPcm = false
        val info = MediaCodec.BufferInfo()
        var inputDone = false
        var outputDone = false
        while (!outputDone) {
            if (!inputDone) {
                val inIdx = codec.dequeueInputBuffer(10_000)
                if (inIdx >= 0) {
                    val inBuf = codec.getInputBuffer(inIdx)!!
                    val n = ex.readSampleData(inBuf, 0)
                    if (n < 0) {
                        codec.queueInputBuffer(inIdx, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                        inputDone = true
                    } else {
                        codec.queueInputBuffer(inIdx, 0, n, ex.sampleTime, 0)
                        if (durationUs > 0) onProgress(min(1f, ex.sampleTime.toFloat() / durationUs))
                        ex.advance()
                    }
                }
            }
            val outIdx = codec.dequeueOutputBuffer(info, 10_000)
            if (outIdx == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                val of = codec.outputFormat
                rate = of.getInteger(MediaFormat.KEY_SAMPLE_RATE)
                channels = of.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
                floatPcm = of.containsKey(MediaFormat.KEY_PCM_ENCODING) &&
                    of.getInteger(MediaFormat.KEY_PCM_ENCODING) == AudioFormat.ENCODING_PCM_FLOAT
            } else if (outIdx >= 0) {
                if (lpA == 0.0) lpA = 1.0 - exp(-2.0 * Math.PI * 150.0 / rate)
                val raw = codec.getOutputBuffer(outIdx)!!.order(ByteOrder.LITTLE_ENDIAN)
                // most decoders give 16-bit samples; some give floats
                if (floatPcm) {
                    val out = raw.asFloatBuffer()
                    val frames = out.remaining() / channels
                    for (f in 0 until frames) {
                        var s = 0.0
                        for (ch in 0 until channels) s += out.get()
                        buf[fill++] = (s / channels).toFloat()
                        if (fill == block) { analyzeBlock(); fill = 0 }
                    }
                } else {
                    val out = raw.asShortBuffer()
                    val frames = out.remaining() / channels
                    for (f in 0 until frames) {
                        var s = 0.0
                        for (ch in 0 until channels) s += out.get()
                        buf[fill++] = (s / channels / 32768.0).toFloat()
                        if (fill == block) { analyzeBlock(); fill = 0 }
                    }
                }
                codec.releaseOutputBuffer(outIdx, false)
                if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) outputDone = true
            }
        }
        codec.stop(); codec.release(); ex.release()

        val duration = if (durationUs > 0) durationUs / 1e6 else blocks * block.toDouble() / rate
        // loudness every half second, scaled so the loudest part of the song is 1.0
        val perStep = max(1, (0.5 * rate / block).toInt())
        val energy = blockLevels.chunked(perStep).map { it.average() }
        val peak = energy.maxOrNull()?.takeIf { it > 0 } ?: 1.0
        return BeatMap(duration, beats, energy.map { min(1.0, it / peak) })
    }

    /** Beats per minute from the gaps between beats (for display). */
    fun bpm(map: BeatMap): Int {
        val gaps = map.beats.zipWithNext { a, b -> b - a }.filter { it in 0.27..2.0 }.sorted()
        if (gaps.isEmpty()) return 0
        var bpm = 60.0 / gaps[gaps.size / 2]
        while (bpm < 80) bpm *= 2
        while (bpm > 180) bpm /= 2
        return bpm.toInt()
    }
}
