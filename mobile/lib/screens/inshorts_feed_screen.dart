import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../providers/app_provider.dart';
import '../widgets/inshorts_card.dart';
import '../widgets/welcome_card.dart';
import 'settings_screen.dart';

class InShortsFeedScreen extends StatefulWidget {
  final bool isBookmarksPage;

  const InShortsFeedScreen({super.key, this.isBookmarksPage = false});

  @override
  State<InShortsFeedScreen> createState() => _InShortsFeedScreenState();
}

class _InShortsFeedScreenState extends State<InShortsFeedScreen> {
  final PageController _pageController = PageController();

  @override
  void initState() {
    super.initState();
    if (widget.isBookmarksPage) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) context.read<AppProvider>().setBookmarkedOnly(true);
      });
    }
  }

  @override
  void dispose() {
    _pageController.dispose();
    super.dispose();
  }

  Future<void> _sync(AppProvider provider) async {
    final messenger = ScaffoldMessenger.of(context);
    messenger.showSnackBar(const SnackBar(content: Text('Syncing your channels… this can take a minute.')));
    final message = await provider.triggerSync();
    if (!mounted || message.isEmpty) return;
    messenger
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(message)));
  }

  Future<void> _openSettings() async {
    await Navigator.push(context, MaterialPageRoute(builder: (_) => const SettingsScreen()));
  }

  /// Wraps non-scrollable content so pull-to-refresh still works.
  Widget _refreshable(AppProvider provider, Widget child) {
    return RefreshIndicator(
      color: const Color(0xFF2563EB),
      onRefresh: provider.refreshFeed,
      child: LayoutBuilder(
        builder: (context, constraints) => SingleChildScrollView(
          physics: const AlwaysScrollableScrollPhysics(),
          child: ConstrainedBox(
            constraints: BoxConstraints(minHeight: constraints.maxHeight),
            child: child,
          ),
        ),
      ),
    );
  }

  Widget _message({
    required IconData icon,
    required Color color,
    required String title,
    required String body,
    String? actionLabel,
    IconData? actionIcon,
    VoidCallback? onAction,
  }) {
    return Container(
      color: Colors.white,
      padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 96),
      alignment: Alignment.center,
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          ExcludeSemantics(
            child: Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(color: color.withValues(alpha: 0.12), shape: BoxShape.circle),
              child: Icon(icon, size: 64, color: color),
            ),
          ),
          const SizedBox(height: 24),
          Semantics(
            header: true,
            child: Text(
              title,
              textAlign: TextAlign.center,
              style: const TextStyle(color: Color(0xFF111827), fontSize: 20, fontWeight: FontWeight.bold),
            ),
          ),
          const SizedBox(height: 12),
          Text(
            body,
            textAlign: TextAlign.center,
            style: const TextStyle(color: Color(0xFF4B5563), fontSize: 15, height: 1.5),
          ),
          if (actionLabel != null && onAction != null) ...[
            const SizedBox(height: 32),
            ElevatedButton.icon(
              onPressed: onAction,
              style: ElevatedButton.styleFrom(
                backgroundColor: const Color(0xFF2563EB),
                foregroundColor: Colors.white,
                minimumSize: const Size(48, 48),
                padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 14),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
              ),
              icon: Icon(actionIcon ?? Icons.refresh_rounded, size: 20),
              label: Text(actionLabel, style: const TextStyle(fontWeight: FontWeight.bold)),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildBody(AppProvider provider) {
    final videos = provider.videos;

    if (provider.showBookmarkedOnly) {
      if (videos.isEmpty) {
        return _message(
          icon: Icons.bookmark_border_rounded,
          color: const Color(0xFFB45309),
          title: 'No bookmarks yet',
          body: 'Tap the bookmark icon on any digest to save it here. Bookmarks are stored on this device and work offline.',
          actionLabel: 'Back to feed',
          actionIcon: Icons.feed_rounded,
          onAction: () => widget.isBookmarksPage ? Navigator.pop(context) : provider.toggleBookmarkedOnly(),
        );
      }
      return _pager(provider);
    }

    if (!provider.hasLoadedOnce || (provider.isLoading && videos.isEmpty)) {
      return Semantics(
        label: 'Loading your feed',
        child: const Center(child: CircularProgressIndicator(color: Color(0xFF2563EB))),
      );
    }

    if (provider.channels.isEmpty) {
      return const WelcomeCard();
    }

    if (videos.isEmpty && provider.errorMessage != null) {
      return _refreshable(
        provider,
        _message(
          icon: provider.isOnline ? Icons.error_outline_rounded : Icons.cloud_off_rounded,
          color: const Color(0xFFDC2626),
          title: provider.isOnline ? 'Something went wrong' : "Can't reach SkimTube",
          body: provider.errorMessage!,
          actionLabel: 'Try again',
          onAction: provider.refreshFeed,
        ),
      );
    }

    if (videos.isEmpty) {
      return _refreshable(
        provider,
        _message(
          icon: provider.isSyncing ? Icons.hourglass_top_rounded : Icons.inbox_rounded,
          color: const Color(0xFF2563EB),
          title: provider.isSyncing ? 'Summarizing new videos…' : "You're all caught up",
          body: provider.isSyncing
              ? 'SkimTube is fetching transcripts and writing digests. New cards will appear here automatically.'
              : 'No new videos from your ${provider.channels.length} channel${provider.channels.length == 1 ? '' : 's'} in the last 24 hours. Pull down to refresh or sync now.',
          actionLabel: provider.isSyncing ? null : 'Sync now',
          actionIcon: Icons.sync_rounded,
          onAction: provider.isSyncing ? null : () => _sync(provider),
        ),
      );
    }

    return RefreshIndicator(
      color: const Color(0xFF2563EB),
      onRefresh: provider.refreshFeed,
      child: _pager(provider),
    );
  }

  Widget _pager(AppProvider provider) {
    final videos = provider.videos;
    return PageView.builder(
      controller: _pageController,
      scrollDirection: Axis.vertical,
      physics: const AlwaysScrollableScrollPhysics(parent: PageScrollPhysics()),
      itemCount: videos.length,
      onPageChanged: (_) => provider.stopTts(),
      itemBuilder: (context, index) => Semantics(
        label: 'Digest ${index + 1} of ${videos.length}',
        child: InShortsCard(video: videos[index]),
      ),
    );
  }

  Widget _headerButton({required String tooltip, required IconData icon, required VoidCallback? onPressed, Color? color}) {
    return IconButton(
      tooltip: tooltip,
      constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
      icon: Icon(icon, color: color ?? Colors.white, size: 24),
      onPressed: onPressed,
    );
  }

  @override
  Widget build(BuildContext context) {
    final provider = context.watch<AppProvider>();
    final topPadding = MediaQuery.of(context).padding.top;
    final showingBookmarks = provider.showBookmarkedOnly;

    return PopScope(
      canPop: true,
      onPopInvokedWithResult: (didPop, result) {
        if (didPop && widget.isBookmarksPage) provider.setBookmarkedOnly(false);
      },
      child: Scaffold(
        backgroundColor: const Color(0xFF0F141C),
        body: Stack(
          children: [
            Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 520),
                child: _buildBody(provider),
              ),
            ),

            // ── Top header overlay ─────────────────────────────────────────
            Positioned(
              top: 0,
              left: 0,
              right: 0,
              child: Container(
                padding: EdgeInsets.fromLTRB(12, topPadding, 4, 8),
                decoration: BoxDecoration(
                  gradient: LinearGradient(
                    begin: Alignment.topCenter,
                    end: Alignment.bottomCenter,
                    colors: [
                      Colors.black.withValues(alpha: 0.8),
                      Colors.black.withValues(alpha: 0.4),
                      Colors.transparent,
                    ],
                  ),
                ),
                child: Row(
                  children: [
                    if (showingBookmarks)
                      Semantics(
                        button: true,
                        label: 'Bookmarks. Go back to feed',
                        excludeSemantics: true,
                        onTap: () => widget.isBookmarksPage ? Navigator.pop(context) : provider.toggleBookmarkedOnly(),
                        child: InkWell(
                          borderRadius: BorderRadius.circular(18),
                          onTap: () => widget.isBookmarksPage ? Navigator.pop(context) : provider.toggleBookmarkedOnly(),
                          child: Container(
                            constraints: const BoxConstraints(minHeight: 48),
                            alignment: Alignment.center,
                            child: Container(
                              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                              decoration: BoxDecoration(
                                color: const Color(0xFF1E293B),
                                borderRadius: BorderRadius.circular(18),
                                border: Border.all(color: const Color(0xFFFF9500), width: 1.5),
                              ),
                              child: const Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  Icon(Icons.arrow_back_rounded, color: Colors.white, size: 16),
                                  SizedBox(width: 6),
                                  Text('Bookmarks',
                                      style: TextStyle(color: Colors.white, fontSize: 13, fontWeight: FontWeight.bold)),
                                ],
                              ),
                            ),
                          ),
                        ),
                      )
                    else
                      Semantics(
                        header: true,
                        label: 'SkimTube',
                        excludeSemantics: true,
                        child: Row(
                          children: [
                            ClipRRect(
                              borderRadius: BorderRadius.circular(8),
                              child: Image.asset('assets/logo.png', width: 30, height: 30, fit: BoxFit.cover),
                            ),
                            const SizedBox(width: 10),
                            const Text(
                              'skimtube',
                              style: TextStyle(
                                color: Colors.white,
                                fontSize: 21,
                                fontWeight: FontWeight.w900,
                                letterSpacing: -0.6,
                                shadows: [Shadow(color: Colors.black54, blurRadius: 6, offset: Offset(0, 1))],
                              ),
                            ),
                          ],
                        ),
                      ),
                    const Spacer(),
                    if (!provider.isOnline && !showingBookmarks)
                      const Tooltip(
                        message: 'Offline — showing saved content',
                        child: Padding(
                          padding: EdgeInsets.symmetric(horizontal: 8),
                          child: Icon(Icons.cloud_off_rounded, color: Color(0xFFFCA5A5), size: 22,
                              semanticLabel: 'Offline'),
                        ),
                      ),
                    if (!widget.isBookmarksPage && !showingBookmarks && provider.channels.isNotEmpty)
                      provider.isSyncing
                          ? Semantics(
                              label: 'Syncing',
                              child: const SizedBox(
                                width: 48,
                                height: 48,
                                child: Center(
                                  child: SizedBox(
                                    width: 20,
                                    height: 20,
                                    child: CircularProgressIndicator(strokeWidth: 2.2, color: Colors.white),
                                  ),
                                ),
                              ),
                            )
                          : _headerButton(
                              tooltip: 'Sync feed now',
                              icon: Icons.sync_rounded,
                              onPressed: () => _sync(provider),
                            ),
                    if (!widget.isBookmarksPage)
                      _headerButton(
                        tooltip: showingBookmarks ? 'Show all digests' : 'Show bookmarks',
                        icon: showingBookmarks ? Icons.bookmark_rounded : Icons.bookmark_border_rounded,
                        color: showingBookmarks ? const Color(0xFFFF9500) : Colors.white,
                        onPressed: provider.toggleBookmarkedOnly,
                      ),
                    if (!widget.isBookmarksPage)
                      _headerButton(tooltip: 'Settings', icon: Icons.settings_rounded, onPressed: _openSettings),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
