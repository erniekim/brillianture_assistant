package main

import (
	"encoding/binary"
	"io"
	"math"
	"sync"
)

// meowcaller (like the WhatsApp codec) works with 16 kHz mono float32 frames of
// 960 samples (60 ms). The WebSocket transports int16 LE PCM.
const (
	frameSamples = 960
	sampleRate   = 16000
)

// floatToS16 converts a mono float32 frame ([-1,1]) to little-endian int16 bytes.
func floatToS16(frame []float32) []byte {
	out := make([]byte, len(frame)*2)
	for i, s := range frame {
		v := s
		if v > 1 {
			v = 1
		} else if v < -1 {
			v = -1
		}
		binary.LittleEndian.PutUint16(out[i*2:], uint16(int16(v*math.MaxInt16)))
	}
	return out
}

// s16ToFloat converts little-endian int16 bytes to mono float32 samples.
func s16ToFloat(buf []byte) []float32 {
	n := len(buf) / 2
	out := make([]float32, n)
	for i := 0; i < n; i++ {
		out[i] = float32(int16(binary.LittleEndian.Uint16(buf[i*2:]))) / math.MaxInt16
	}
	return out
}

// pcmSource is an AudioSource fed by TTS audio arriving from Python. ReadFrame
// never blocks: when the queue is empty it returns (nil, nil), which the media
// engine renders as a silence frame. It only returns io.EOF after Close.
type pcmSource struct {
	mu     sync.Mutex
	queue  [][]float32
	maxLen int
	closed bool
	buf    []int16 // partial-frame accumulator
}

func newPCMSource(maxFrames int) *pcmSource {
	if maxFrames < 1 {
		maxFrames = 1
	}
	return &pcmSource{maxLen: maxFrames}
}

// Push appends raw int16 samples, emitting complete frames. On overflow the
// oldest queued frame is dropped to bound latency.
func (s *pcmSource) Push(samples []int16) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed {
		return
	}
	s.buf = append(s.buf, samples...)
	for len(s.buf) >= frameSamples {
		frame := make([]float32, frameSamples)
		for i := 0; i < frameSamples; i++ {
			frame[i] = float32(s.buf[i]) / math.MaxInt16
		}
		s.buf = s.buf[frameSamples:]
		if len(s.queue) >= s.maxLen {
			s.queue = s.queue[1:]
		}
		s.queue = append(s.queue, frame)
	}
	// Re-slice so the backing array of the consumed prefix can be released.
	if len(s.buf) == 0 {
		s.buf = nil
	}
}

// Flush drops every queued frame and any partial frame (barge-in).
func (s *pcmSource) Flush() {
	s.mu.Lock()
	s.queue = nil
	s.buf = nil
	s.mu.Unlock()
}

// Pending reports how many complete frames are still queued for playback.
func (s *pcmSource) Pending() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.queue)
}

// ReadFrame implements meowcaller.AudioSource.
func (s *pcmSource) ReadFrame() ([]float32, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed {
		return nil, io.EOF
	}
	if len(s.queue) == 0 {
		return nil, nil
	}
	frame := s.queue[0]
	s.queue = s.queue[1:]
	return frame, nil
}

// Close implements meowcaller.AudioSource.
func (s *pcmSource) Close() error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.closed = true
	s.queue = nil
	s.buf = nil
	return nil
}
