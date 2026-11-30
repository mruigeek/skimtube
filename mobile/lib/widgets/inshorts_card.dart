import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import 'package:provider/provider.dart';
import 'package:share_plus/share_plus.dart';
import 'package:url_launcher/url_launcher.dart';

import '../models/video.dart';
import '../providers/app_provider.dart';
import 'full_summary_modal.dart';

Future<void> openYouTubeVideo(BuildContext context, String videoId) async {
  final messenger = ScaffoldMessenger.maybeOf(context);
  final uri = Uri.parse('https://www.youtube.com/watch?v=$videoId');
  bool opened = false;
  try {
    opened = await launchUrl(uri, mode: LaunchMode.externalApplication);
  } catch (_) {}
  if (!opened) {
    messenger?.showSnackBar(const SnackBar(content: Text("Couldn't open YouTube on this device.")));
  }
}

String formatPublishedAt(String publishedAtStr) {
  try {
    return DateFormat('d MMM yyyy, h:mm a').format(DateTime.parse(publishedAtStr).toLocal());
  } catch (_) {
    return '';
  }
}

class InShortsCard extends StatelessWidget {
  final VideoModel video;

  const InShortsCard({super.key, required this.video});

  static const _actionColor = Color(0xFF374151);

  void _shareSummary() {
    final summary = video.shortSummary.isEmpty ? '' : '${video.shortSummary}\n\n';
    Share.share(
      '${video.title}\n\n$summary'
      'Watch: https://www.youtube.com/watch?v=${video.videoId}\n\nAI summary by SkimTube',
      subject: video.title,
    );
  }

  Widget _pendingSummary(bool working) {
    return Semantics(
      liveRegion: true,
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (working)
            const Padding(
              padding: EdgeInsets.only(top: 2, right: 10),
              child: SizedBox(
                  width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2, color: Color(0xFF2563EB))),
            )
          else
            const Padding(
              padding: EdgeInsets.only(right: 8),
              child: Icon(Icons.hourglass_top_rounded, size: 18, color: Color(0xFF4B5563)),
            ),
          Expanded(
            child: Text(
              working
                  ? 'Summarizing this video…'
                  : "The summary isn't ready yet. Pull down to refresh, or watch it on YouTube.",
              style: const TextStyle(color: Color(0xFF374151), fontSize: 15, height: 1.5),
            ),
          ),
        ],
      ),
    );
  }

  Widget _aiLabel() {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Row(
        children: [
          const Icon(Icons.auto_awesome_rounded, size: 14, color: Color(0xFF4B5563)),
          const SizedBox(width: 6),
          Flexible(
            child: Text(
              video.isDescriptionBased ? 'AI summary · from the video description' : 'AI summary',
              style: const TextStyle(color: Color(0xFF4B5563), fontSize: 12, fontWeight: FontWeight.w600),
            ),
          ),
        ],
      ),
    );
  }

  void _showFullSummaryModal(BuildContext context) {
    context.read<AppProvider>().stopTts();
    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (ctx) => FullSummaryModal(videoId: video.videoId, fallbackVideo: video),
    );
  }

  Widget _action({
    required String tooltip,
    required IconData icon,
    required VoidCallback onPressed,
    Color color = _actionColor,
    bool? selected,
  }) {
    return IconButton(
      tooltip: tooltip,
      isSelected: selected,
      constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
      iconSize: 22,
      icon: Icon(icon, color: color),
      onPressed: onPressed,
    );
  }

  @override
  Widget build(BuildContext context) {
    final provider = context.watch<AppProvider>();
    final isSpeaking = provider.isPlayingTts && provider.currentlySpeakingVideoId == video.videoId;
    final isBookmarked = provider.isBookmarked(video.videoId);
    final published = formatPublishedAt(video.publishedAt);

    return Container(
      color: Colors.white,
      child: LayoutBuilder(
        builder: (context, constraints) {
          final thumbnailHeight = constraints.maxWidth * (9 / 16);

          return Stack(
            children: [
              Column(
                children: [
                  SizedBox(
                    height: thumbnailHeight,
                    width: double.infinity,
                    child: Semantics(
                      image: true,
                      label: 'Thumbnail for ${video.title}',
                      excludeSemantics: true,
                      child: CachedNetworkImage(
                        imageUrl: 'https://i.ytimg.com/vi/${video.videoId}/hqdefault.jpg',
                        fit: BoxFit.cover,
                        placeholder: (context, url) => Container(color: const Color(0xFF0F141C)),
                        errorWidget: (context, url, error) => Container(
                          color: const Color(0xFF0F141C),
                          child: const Icon(Icons.play_circle_outline, size: 64, color: Colors.white70),
                        ),
                      ),
                    ),
                  ),
                  Expanded(
                    child: Container(
                      width: double.infinity,
                      color: Colors.white,
                      padding: const EdgeInsets.fromLTRB(18, 20, 18, 84),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Semantics(
                            label: published.isEmpty
                                ? 'Channel ${video.channelName}'
                                : 'Channel ${video.channelName}, published $published',
                            excludeSemantics: true,
                            child: Row(
                              children: [
                                Flexible(
                                  child: Text(
                                    video.channelName.toUpperCase(),
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: const TextStyle(
                                      color: Color(0xFFBE123C),
                                      fontSize: 12,
                                      fontWeight: FontWeight.w800,
                                      letterSpacing: 0.2,
                                    ),
                                  ),
                                ),
                                if (published.isNotEmpty) ...[
                                  const Text('  •  ', style: TextStyle(color: Color(0xFF6B7280), fontSize: 12)),
                                  Text(
                                    published,
                                    style: const TextStyle(
                                      color: Color(0xFF4B5563),
                                      fontSize: 12,
                                      fontWeight: FontWeight.w600,
                                    ),
                                  ),
                                ],
                              ],
                            ),
                          ),
                          const SizedBox(height: 8),
                          Semantics(
                            header: true,
                            child: Text(
                              video.title,
                              maxLines: 3,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(
                                color: Color(0xFF111827),
                                fontSize: 18,
                                fontWeight: FontWeight.w800,
                                height: 1.3,
                                letterSpacing: -0.3,
                              ),
                            ),
                          ),
                          const SizedBox(height: 12),
                          if (video.isPending)
                            _pendingSummary(provider.isSummarizing(video.videoId))
                          else ...[
                            _aiLabel(),
                            Expanded(
                              child: ShaderMask(
                                shaderCallback: (rect) => const LinearGradient(
                                  begin: Alignment.topCenter,
                                  end: Alignment.bottomCenter,
                                  colors: [Colors.black, Colors.black, Colors.transparent],
                                  stops: [0, 0.85, 1],
                                ).createShader(rect),
                                blendMode: BlendMode.dstIn,
                                child: ClipRect(
                                  child: Text(
                                    video.shortSummary,
                                    overflow: TextOverflow.clip,
                                    style: const TextStyle(
                                      color: Color(0xFF374151),
                                      fontSize: 15,
                                      height: 1.55,
                                    ),
                                  ),
                                ),
                              ),
                            ),
                          ],
                        ],
                      ),
                    ),
                  ),
                ],
              ),

              // ── Actions tab (read aloud, bookmark, share) ──────────────────
              Positioned(
                top: thumbnailHeight - 48,
                right: 0,
                child: Container(
                  height: 48,
                  padding: const EdgeInsets.symmetric(horizontal: 4),
                  decoration: const BoxDecoration(
                    color: Colors.white,
                    borderRadius: BorderRadius.only(topLeft: Radius.circular(14)),
                  ),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      _action(
                        tooltip: isSpeaking ? 'Stop reading aloud' : 'Read summary aloud',
                        icon: isSpeaking ? Icons.stop_circle_rounded : Icons.volume_up_rounded,
                        color: isSpeaking ? const Color(0xFF2563EB) : _actionColor,
                        selected: isSpeaking,
                        onPressed: () => provider.speakShortSummary(video),
                      ),
                      _action(
                        tooltip: isBookmarked ? 'Remove bookmark' : 'Bookmark',
                        icon: isBookmarked ? Icons.bookmark_rounded : Icons.bookmark_border_rounded,
                        color: isBookmarked ? const Color(0xFFB45309) : _actionColor,
                        selected: isBookmarked,
                        onPressed: () => provider.toggleBookmark(video),
                      ),
                      _action(tooltip: 'Share', icon: Icons.share_rounded, onPressed: _shareSummary),
                    ],
                  ),
                ),
              ),

              // ── Footer (open full digest / watch on YouTube) ───────────────
              Positioned(
                bottom: 0,
                left: 0,
                right: 0,
                child: Material(
                  color: const Color(0xFF1E293B),
                  child: SafeArea(
                    top: false,
                    child: Row(
                      children: [
                        Expanded(
                          child: Semantics(
                            button: true,
                            label: 'Open full digest',
                            excludeSemantics: true,
                            onTap: video.isPending ? null : () => _showFullSummaryModal(context),
                            child: InkWell(
                              onTap: video.isPending ? null : () => _showFullSummaryModal(context),
                              child: const Padding(
                                padding: EdgeInsets.fromLTRB(18, 12, 8, 12),
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    Row(
                                      children: [
                                        Flexible(
                                          child: Text(
                                            'Read the full digest',
                                            style: TextStyle(
                                                color: Colors.white, fontSize: 14, fontWeight: FontWeight.bold),
                                          ),
                                        ),
                                        SizedBox(width: 4),
                                        Icon(Icons.keyboard_arrow_up_rounded, color: Colors.white, size: 20),
                                      ],
                                    ),
                                    SizedBox(height: 2),
                                    Text(
                                      'TL;DR and key takeaways',
                                      maxLines: 1,
                                      overflow: TextOverflow.ellipsis,
                                      style: TextStyle(color: Color(0xFFCBD5E1), fontSize: 12),
                                    ),
                                  ],
                                ),
                              ),
                            ),
                          ),
                        ),
                        Padding(
                          padding: const EdgeInsets.only(right: 8),
                          child: IconButton(
                            tooltip: 'Watch on YouTube',
                            iconSize: 30,
                            constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
                            icon: const Icon(Icons.play_circle_fill, color: Color(0xFFFF0000)),
                            onPressed: () => openYouTubeVideo(context, video.videoId),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ],
          );
        },
      ),
    );
  }
}
