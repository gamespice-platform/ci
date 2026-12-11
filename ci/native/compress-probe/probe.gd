extends Node
# The native compress gate (scripts/check-native-compress.sh): run as an exported release build, compress a 4x4 image the way
# a game's runtime image prep does (S3TC, RGB and RGBA) and print one COMPRESS_PROBE line per case. Exit 0 only when every
# case came back compressed. The official 4.7.2 template has no BC compressor (etcpak registers it in editor builds only),
# so it prints "err=Unavailable" and exits 1; a template built with betsy_export_templates=yes compresses on the GPU
# through a local RenderingDevice, which only Forward+ and Mobile have.

const CASES: Array[Array] = [
	["s3tc_rgb", Image.FORMAT_RGB8, Image.USED_CHANNELS_RGB],
	["s3tc_rgba", Image.FORMAT_RGBA8, Image.USED_CHANNELS_RGBA],
]


func _ready() -> void:
	var driver: String = RenderingServer.get_current_rendering_driver_name()
	var method: String = RenderingServer.get_current_rendering_method()
	var ok: bool = true
	for c: Array in CASES:
		var img: Image = Image.create_empty(4, 4, false, c[1])
		img.fill(Color(0.8, 0.3, 0.1, 0.5))
		var err: Error = img.compress(Image.COMPRESS_S3TC, Image.COMPRESS_SOURCE_GENERIC, c[2])
		var compressed: bool = img.is_compressed()
		ok = ok and err == OK and compressed
		print("COMPRESS_PROBE case=%s err=%s compressed=%s format=%d driver=%s method=%s" % [
			c[0], error_string(err), compressed, img.get_format(), driver, method])
	print("COMPRESS_PROBE result=%s" % ("pass" if ok else "fail"))
	get_tree().quit(0 if ok else 1)
