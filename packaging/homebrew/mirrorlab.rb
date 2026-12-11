cask "mirrorlab" do
  version "3.0.0"
  sha256 "SHA256_MACOS_ARM64_DMG"

  url "https://github.com/TrinaxCode/mirrorlab/releases/download/v#{version}/MirrorLab-#{version}-macos-arm64.dmg"
  name "MirrorLab"
  desc "Virtual camera with background blur, auto-framing and hand-gesture control"
  homepage "https://github.com/TrinaxCode/mirrorlab"

  livecheck do
    url :url
    strategy :github_latest
  end

  depends_on arch: :arm64
  depends_on macos: ">= :ventura"

  app "MirrorLab.app"

  zap trash: [
    "~/.cache/mirrorlab",
    "~/.config/mirrorlab",
  ]

  caveats <<~EOS
    MirrorLab is ad-hoc signed (not notarised). On first launch, right-click
    MirrorLab.app and choose Open.
    Publishing to Zoom, Meet or Teams requires OBS Studio's Virtual Camera
    activated once from inside OBS.
  EOS
end
