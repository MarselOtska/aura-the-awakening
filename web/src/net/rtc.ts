// WebRTC raw-video fallback. Signalling rides on the session socket as `rtc` messages.
import type { RtcMsg } from '../shared/protocol'
import type { SessionSocket } from './session'

const ICE: RTCConfiguration = { iceServers: [] } // LAN only; no third-party STUN

/** Phone side: offer the camera track to the desktop. */
export async function offerCamera(sock: SessionSocket, stream: MediaStream): Promise<() => void> {
  const pc = new RTCPeerConnection(ICE)
  stream.getVideoTracks().forEach((t) => pc.addTrack(t, stream))
  pc.onicecandidate = (e) => {
    if (e.candidate) sock.send({ type: 'rtc', kind: 'ice', data: e.candidate.toJSON() })
  }
  const off = sock.onMessage(async (m) => {
    if (m.type !== 'rtc') return
    if (m.kind === 'answer') await pc.setRemoteDescription(m.data as RTCSessionDescriptionInit)
    else if (m.kind === 'ice') await pc.addIceCandidate(m.data as RTCIceCandidateInit).catch(() => undefined)
  })
  const offer = await pc.createOffer()
  await pc.setLocalDescription(offer)
  sock.send({ type: 'rtc', kind: 'offer', data: pc.localDescription?.toJSON() })
  return () => {
    off()
    pc.close()
  }
}

/** Desktop side: accept an offer and hand the remote track to `onStream` (fed into the vision pipeline). */
export function acceptRemoteCamera(sock: SessionSocket, onStream: (s: MediaStream) => void): () => void {
  let pc: RTCPeerConnection | null = null
  const off = sock.onMessage(async (m) => {
    if (m.type !== 'rtc') return
    const msg = m as RtcMsg
    if (msg.kind === 'offer') {
      pc?.close()
      pc = new RTCPeerConnection(ICE)
      pc.ontrack = (e) => onStream(e.streams[0] ?? new MediaStream([e.track]))
      pc.onicecandidate = (e) => {
        if (e.candidate) sock.send({ type: 'rtc', kind: 'ice', data: e.candidate.toJSON() })
      }
      await pc.setRemoteDescription(msg.data as RTCSessionDescriptionInit)
      const answer = await pc.createAnswer()
      await pc.setLocalDescription(answer)
      sock.send({ type: 'rtc', kind: 'answer', data: pc.localDescription?.toJSON() })
    } else if (msg.kind === 'ice' && pc) {
      await pc.addIceCandidate(msg.data as RTCIceCandidateInit).catch(() => undefined)
    }
  })
  return () => {
    off()
    pc?.close()
  }
}
