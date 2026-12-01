// Runs on the browser's sound thread. It hands the microphone sound to the
// page in small pieces, so the page can send it to the laptop.

class Capture extends AudioWorkletProcessor {
  process(inputs) {
    const channel = inputs[0]?.[0];
    if (channel && channel.length) this.port.postMessage(channel.slice(0));
    return true;
  }
}

registerProcessor("capture", Capture);
