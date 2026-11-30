import 'package:flutter/material.dart';
import 'package:flutter_markdown/flutter_markdown.dart';
import 'package:provider/provider.dart';
import 'package:url_launcher/url_launcher.dart';
import '../models/video.dart';
import '../providers/app_provider.dart';
import 'inshorts_card.dart';

class FullSummaryModal extends StatefulWidget {
  final String videoId;
  final VideoModel fallbackVideo;

  const FullSummaryModal({
    super.key,
    required this.videoId,
    required this.fallbackVideo,
  });

  @override
  State<FullSummaryModal> createState() => _FullSummaryModalState();
}

class _FullSummaryModalState extends State<FullSummaryModal> {
  VideoModel? _fullVideo;
  bool _isLoading = true;
  bool _detailUnavailable = false;

  @override
  void initState() {
    super.initState();
    _loadFullDetail();
  }

  Future<void> _loadFullDetail() async {
    final provider = Provider.of<AppProvider>(context, listen: false);
    try {
      final detail = await provider.fetchFullVideoDetail(widget.videoId);
      if (mounted) {
        setState(() {
          _fullVideo = detail;
          _isLoading = false;
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() {
          _fullVideo = widget.fallbackVideo;
          _detailUnavailable = !widget.fallbackVideo.hasFullSummary;
          _isLoading = false;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final video = _fullVideo ?? widget.fallbackVideo;
    final String summaryContent = video.fullSummary;

    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 520),
        child: Container(
          height: MediaQuery.of(context).size.height * 0.88,
          decoration: const BoxDecoration(
            color: Color(0xFF141923),
            borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
          ),
          child: Column(
            children: [
              // Drag Handle
              const SizedBox(height: 12),
              Container(
                width: 40,
                height: 4,
                decoration: BoxDecoration(
                  color: Colors.white38,
                  borderRadius: BorderRadius.circular(2),
                ),
              ),
              const SizedBox(height: 12),

              // Modal Header
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 20),
                child: Row(
                  children: [
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            video.publishedAt.isNotEmpty
                                ? '${video.channelName.toUpperCase()} • ${formatPublishedAt(video.publishedAt)}'
                                : video.channelName.toUpperCase(),
                            style: const TextStyle(
                              color: Color(0xFFFCA5A5),
                              fontSize: 13,
                              fontWeight: FontWeight.bold,
                            ),
                          ),
                          const SizedBox(height: 4),
                          Text(
                            video.title,
                            maxLines: 3,
                            semanticsLabel: video.title,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              color: Colors.white,
                              fontSize: 17,
                              fontWeight: FontWeight.bold,
                            ),
                          ),
                        ],
                      ),
                    ),
                    IconButton(
                      tooltip: 'Close',
                      onPressed: () => Navigator.pop(context),
                      icon: const Icon(Icons.close_rounded, color: Colors.white),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 12),

              // Single Full Summary Markdown Content View
              Expanded(
                child: _isLoading
                    ? Semantics(
                        label: 'Loading full digest',
                        child: const Center(child: CircularProgressIndicator(color: Color(0xFF2563EB))),
                      )
                    : Column(
                        children: [
                          if (_detailUnavailable)
                            Container(
                              margin: const EdgeInsets.fromLTRB(20, 0, 20, 8),
                              padding: const EdgeInsets.all(12),
                              decoration: BoxDecoration(
                                color: const Color(0xFF3B2F12),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: const Row(
                                children: [
                                  Icon(Icons.cloud_off_rounded, color: Color(0xFFFCD34D), size: 20),
                                  SizedBox(width: 10),
                                  Expanded(
                                    child: Text(
                                      "The full digest couldn't be loaded. Showing the short summary instead.",
                                      style: TextStyle(color: Color(0xFFFDE68A), fontSize: 13, height: 1.4),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          Padding(
                            padding: const EdgeInsets.fromLTRB(20, 0, 20, 4),
                            child: Row(
                              children: [
                                const Icon(Icons.auto_awesome_rounded, color: Color(0xFFCBD5E1), size: 16),
                                const SizedBox(width: 8),
                                Expanded(
                                  child: Text(
                                    video.isDescriptionBased
                                        ? 'AI summary of the video description. It may contain mistakes. Watch the video for full context.'
                                        : 'AI summary of the video captions. It may contain mistakes. Watch the video for full context.',
                                    style: const TextStyle(color: Color(0xFFCBD5E1), fontSize: 12.5, height: 1.4),
                                  ),
                                ),
                              ],
                            ),
                          ),
                          Expanded(child: _buildMarkdownView(summaryContent)),
                        ],
                      ),
              ),

              // Bottom Action Bar: Open on YouTube
              Container(
                padding: const EdgeInsets.all(16),
                decoration: const BoxDecoration(
                  color: Color(0xFF1E2634),
                  borderRadius: BorderRadius.vertical(top: Radius.circular(16)),
                ),
                child: SafeArea(
                  top: false,
                  child: SizedBox(
                    width: double.infinity,
                    child: ElevatedButton.icon(
                      onPressed: () => openYouTubeVideo(context, widget.videoId),
                      style: ElevatedButton.styleFrom(
                        backgroundColor: const Color(0xFFFF0000),
                        foregroundColor: Colors.white,
                        minimumSize: const Size.fromHeight(52),
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(12),
                        ),
                      ),
                      icon: const Icon(Icons.play_arrow_rounded, size: 22),
                      label: const Text(
                        'Watch Video on YouTube',
                        style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold),
                      ),
                    ),
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  String _cleanMarkdownContent(String raw) {
    // 1. Remove TL;DR header and its content block up to ## Key Takeaways
    String clean = raw.replaceAll(
      RegExp(r'##\s*TL;?DR[\s\S]*?(?=##\s*Key Takeaways|##\s*Detailed Breakdown|$)', caseSensitive: false),
      '',
    );

    // 2. Clean out meta-attribution phrases & opening filler phrases
    clean = clean.replaceAll(
      RegExp(
        r'\b(The speaker begins by stating that|The speaker begins by stating|The speaker begins by|The speaker states that|The speaker states|The speaker opens with|The speaker mentions that|The speaker mentions|The speaker explains that|The speaker explains|The speaker discusses|The speaker suggests|The speaker advises|The speaker highlights|The presenter begins by stating|The presenter begins by|The presenter recommends|The presenter suggests|The presenter advises|The video begins by stating|The video begins by|The video starts by stating|The video starts by|The video starts with|The video discusses|The video covers|The author explains|In this video|According to the speaker)\b\s*',
        caseSensitive: false,
      ),
      '',
    );

    // 3. Clean any leftover standalone "that " at sentence or bullet starts
    clean = clean.replaceAll(RegExp(r'(^|\n|-\s+)\s*that\s+', caseSensitive: false), r'\1');

    // 4. Ensure capital first letter after bullet points
    clean = clean.replaceAllMapped(
      RegExp(r'(-\s+)([a-z])'),
      (match) => '${match.group(1)}${match.group(2)!.toUpperCase()}',
    );

    return clean.trim();
  }

  Widget _buildMarkdownView(String markdownContent) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 20),
      child: Markdown(
        data: _cleanMarkdownContent(markdownContent),
        physics: const BouncingScrollPhysics(),
        onTapLink: (text, href, title) {
          final uri = href == null ? null : Uri.tryParse(href);
          if (uri != null && uri.scheme == 'https' && (uri.host == 'youtube.com' || uri.host.endsWith('.youtube.com'))) {
            launchUrl(uri, mode: LaunchMode.externalApplication);
          }
        },
        styleSheet: MarkdownStyleSheet(
          h1: const TextStyle(color: Colors.white, fontSize: 20, fontWeight: FontWeight.bold),
          h2: const TextStyle(color: Color(0xFF60A5FA), fontSize: 17, fontWeight: FontWeight.bold, height: 1.8),
          h3: const TextStyle(color: Color(0xFFE2E8F0), fontSize: 15, fontWeight: FontWeight.bold),
          p: const TextStyle(color: Color(0xFFE2E8F0), fontSize: 15, height: 1.6),
          listBullet: const TextStyle(color: Color(0xFF60A5FA), fontSize: 16),
          a: const TextStyle(color: Color(0xFF93C5FD), decoration: TextDecoration.underline),
          blockquote: const TextStyle(color: Color(0xFFCBD5E1), fontStyle: FontStyle.italic),
          blockquoteDecoration: BoxDecoration(
            color: const Color(0xFF1E293B),
            borderRadius: BorderRadius.circular(8),
            border: const Border(left: BorderSide(color: Color(0xFF2563EB), width: 4)),
          ),
        ),
      ),
    );
  }
}
