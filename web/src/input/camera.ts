// Local camera input: VisionClient results -> head and hand normalizers -> action bus.
// Used for the desktop webcam and for a phone camera track received over WebRTC.
import { actions } from './bus'
import { HandNormalizer, HeadNormalizer } from './normalize'
import { VisionClient, openCamera } from '../vision/client'

export class CameraInput {
  readonly head = new HeadNormalizer('head')
  readonly hand = new HandNormalizer('hand')
  readonly vision = new VisionClient()
  video: HTMLVideoElement
  stream: MediaStream | null = null
  private tickTimer = 0

  constructor() {
    this.video = document.createElement('video')
    this.video.muted = true
    this.video.playsInline = true
    this.video.autoplay = true
    this.vision.onResult = (r, now) => {
      for (const a of this.head.update(r.face, now)) actions.emit(a)
      if (r.hands) for (const a of this.hand.update(r.hands, now)) actions.emit(a)
    }
  }

  /** Explicit user action only: never call on load. */
  async startLocal(facing: 'user' | 'environment' = 'user'): Promise<void> {
    this.stream = await openCamera(facing)
    await this.startStream(this.stream)
  }

  async startStream(stream: MediaStream): Promise<void> {
    this.video.srcObject = stream
    await this.video.play().catch(() => undefined)
    if (this.vision.stats.backend === 'none') await this.vision.init()
    this.vision.start(this.video)
    window.clearInterval(this.tickTimer)
    this.tickTimer = window.setInterval(() => {
      const now = performance.now()
      for (const a of this.head.update(undefined, now)) actions.emit(a)
    }, 100)
  }

  dispose(): void {
    window.clearInterval(this.tickTimer)
    this.vision.dispose()
    this.stream?.getTracks().forEach((t) => t.stop())
    this.stream = null
    this.video.srcObject = null
  }
}
