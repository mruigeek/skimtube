import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:url_launcher/url_launcher.dart';

import '../models/channel.dart';
import '../providers/app_provider.dart';
import '../services/api_service.dart';
import 'inshorts_feed_screen.dart';

class SettingsScreen extends StatefulWidget {
  const SettingsScreen({super.key});

  @override
  State<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends State<SettingsScreen> {
  static const _surface = Color(0xFF181F2B);
  static const _muted = Color(0xFFB6BFCC);

  Future<void> _showAddChannelDialog() async {
    final added = await showDialog<ChannelModel>(
      context: context,
      builder: (_) => const _AddChannelDialog(),
    );
    if (added != null && mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Added ${added.name}. Summarizing its latest videos…')),
      );
    }
  }

  Future<void> _confirmRemove(ChannelModel channel) async {
    final provider = context.read<AppProvider>();
    final messenger = ScaffoldMessenger.of(context);
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: const Color(0xFF1E2634),
        title: const Text('Remove channel?', style: TextStyle(color: Colors.white)),
        content: Text(
          'Stop following ${channel.name}? Its digests will disappear from your feed. Bookmarks are kept.',
          style: const TextStyle(color: _muted, height: 1.4),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Cancel', style: TextStyle(color: Colors.white)),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            style: FilledButton.styleFrom(backgroundColor: const Color(0xFFDC2626)),
            child: const Text('Remove'),
          ),
        ],
      ),
    );
    if (confirmed != true) return;

    final index = await provider.removeChannel(channel.channelId);
    messenger
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(
        content: Text('Removed ${channel.name}.'),
        duration: const Duration(seconds: 6),
        action: SnackBarAction(
          label: 'UNDO',
          textColor: const Color(0xFF93C5FD),
          onPressed: () => provider.restoreChannel(channel, index),
        ),
      ));
  }

  Future<void> _sync(AppProvider provider) async {
    final messenger = ScaffoldMessenger.of(context);
    final message = await provider.triggerSync();
    if (mounted && message.isNotEmpty) {
      messenger.showSnackBar(SnackBar(content: Text(message)));
    }
  }

  void _showPrivacyPolicyDialog() {
    showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: const Color(0xFF1E2634),
        title: const Text('Privacy & data', style: TextStyle(color: Colors.white)),
        content: const SingleChildScrollView(
          child: Text(
            '• No accounts, no ads, no analytics or tracking SDKs.\n\n'
            '• Your channel list and bookmarks are stored only on this device.\n\n'
            '• To build your feed, the app sends the YouTube channel IDs you follow to the SkimTube server. '
            'The server keeps public channel IDs and video summaries only, and deletes summaries after 24 hours.\n\n'
            '• To summarize a video, this device downloads its public captions from YouTube and sends only the caption text to the server. '
            'The text is used once to write the summary (with Google Gemini when configured) and is not stored.\n\n'
            '• Like any web service, the server sees your IP address. It is used for rate limiting and may appear in short-lived server logs.\n\n'
            '• Read-aloud uses your device\'s built-in text-to-speech engine.',
            style: TextStyle(color: _muted, fontSize: 14, height: 1.45),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('Close', style: TextStyle(color: Color(0xFF93C5FD))),
          ),
        ],
      ),
    );
  }

  void _showAboutDialog(String? contactEmail) {
    showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: const Color(0xFF1E2634),
        title: const Text('About & legal', style: TextStyle(color: Colors.white)),
        content: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              const Text(
                '• SkimTube is not affiliated with, endorsed by, or sponsored by YouTube or Google. '
                'YouTube is a trademark of Google LLC.\n\n'
                '• Summaries are written by AI from each video\'s public captions or description. They can contain '
                'mistakes, and they are no substitute for the original video. Every card links back to the creator\'s video.\n\n'
                '• SkimTube never shows or stores full transcripts.\n\n'
                '• Creators can ask for their channel to be removed. We delete its summaries and stop adding it.',
                style: TextStyle(color: _muted, fontSize: 14, height: 1.45),
              ),
              if (contactEmail != null) ...[
                const SizedBox(height: 12),
                TextButton.icon(
                  onPressed: () => launchUrl(Uri(
                    scheme: 'mailto',
                    path: contactEmail,
                    queryParameters: {'subject': 'SkimTube creator removal request'},
                  )),
                  icon: const Icon(Icons.mail_outline_rounded, color: Color(0xFF93C5FD)),
                  label: Text('Creator requests: $contactEmail', style: const TextStyle(color: Color(0xFF93C5FD))),
                ),
              ],
            ],
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('Close', style: TextStyle(color: Color(0xFF93C5FD))),
          ),
        ],
      ),
    );
  }

  Widget _sectionTitle(String text, {Widget? trailing}) {
    return Padding(
      padding: const EdgeInsets.only(top: 28, bottom: 8),
      child: Row(
        children: [
          Expanded(
            child: Semantics(
              header: true,
              child: Text(text, style: const TextStyle(color: Colors.white, fontSize: 18, fontWeight: FontWeight.bold)),
            ),
          ),
          if (trailing != null) trailing,
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final provider = context.watch<AppProvider>();
    final channels = provider.channels;

    return Scaffold(
      backgroundColor: const Color(0xFF0F141C),
      appBar: AppBar(
        backgroundColor: const Color(0xFF141923),
        foregroundColor: Colors.white,
        title: const Text('Settings', style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
        elevation: 0,
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: channels.length >= ApiService.maxChannels ? null : _showAddChannelDialog,
        backgroundColor: const Color(0xFF2563EB),
        foregroundColor: Colors.white,
        icon: const Icon(Icons.add_rounded),
        label: const Text('Add channel', style: TextStyle(fontWeight: FontWeight.bold)),
      ),
      body: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 520),
          child: ListView(
            padding: const EdgeInsets.fromLTRB(20, 4, 20, 100),
            children: [
              _sectionTitle(
                'Your channels',
                trailing: Text('${channels.length}/${ApiService.maxChannels}',
                    style: const TextStyle(color: _muted, fontSize: 13)),
              ),
              if (channels.isEmpty)
                Container(
                  padding: const EdgeInsets.all(18),
                  decoration: BoxDecoration(
                    color: _surface,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: Colors.white12),
                  ),
                  child: const Text(
                    'You are not following any channels yet. Tap "Add channel" and paste a YouTube @handle or channel link.',
                    style: TextStyle(color: _muted, fontSize: 14, height: 1.45),
                  ),
                )
              else
                ...channels.map((channel) => Container(
                      key: ValueKey(channel.channelId),
                      margin: const EdgeInsets.only(bottom: 10),
                      decoration: BoxDecoration(
                        color: _surface,
                        borderRadius: BorderRadius.circular(12),
                        border: Border.all(color: Colors.white12),
                      ),
                      child: ListTile(
                        contentPadding: const EdgeInsets.only(left: 16, right: 4),
                        leading: const Icon(Icons.play_circle_fill, color: Color(0xFFFF0000), size: 28),
                        title: Text(channel.name,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(color: Colors.white, fontSize: 15, fontWeight: FontWeight.bold)),
                        subtitle: Text(channel.channelId,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(color: _muted, fontSize: 12.5)),
                        trailing: IconButton(
                          tooltip: 'Remove ${channel.name}',
                          icon: const Icon(Icons.delete_outline_rounded, color: Color(0xFFFCA5A5)),
                          onPressed: () => _confirmRemove(channel),
                        ),
                      ),
                    )),
              const SizedBox(height: 8),
              SizedBox(
                width: double.infinity,
                child: ElevatedButton.icon(
                  onPressed: (provider.isSyncing || channels.isEmpty) ? null : () => _sync(provider),
                  style: ElevatedButton.styleFrom(
                    backgroundColor: const Color(0xFF047857),
                    foregroundColor: Colors.white,
                    disabledBackgroundColor: const Color(0xFF26303F),
                    disabledForegroundColor: _muted,
                    minimumSize: const Size.fromHeight(52),
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
                  ),
                  icon: provider.isSyncing
                      ? const SizedBox(
                          width: 20, height: 20, child: CircularProgressIndicator(color: Colors.white, strokeWidth: 2))
                      : const Icon(Icons.sync_rounded),
                  label: Text(
                    provider.isSyncing ? 'Syncing…' : 'Sync & summarize now',
                    style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
                  ),
                ),
              ),
              const Padding(
                padding: EdgeInsets.only(top: 8),
                child: Text(
                  'Your feed shows videos published in the last 24 hours. The server also refreshes every channel once a day.',
                  style: TextStyle(color: _muted, fontSize: 12.5, height: 1.4),
                ),
              ),
              _sectionTitle('More'),
              Material(
                color: _surface,
                clipBehavior: Clip.antiAlias,
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(16),
                  side: const BorderSide(color: Colors.white12),
                ),
                child: Column(
                  children: [
                    ListTile(
                      leading: const Icon(Icons.bookmark_rounded, color: Color(0xFFFF9500)),
                      title: const Text('Bookmarks',
                          style: TextStyle(color: Colors.white, fontSize: 15, fontWeight: FontWeight.bold)),
                      subtitle: Text(
                        '${provider.bookmarks.length} saved on this device',
                        style: const TextStyle(color: _muted, fontSize: 12.5),
                      ),
                      trailing: const Icon(Icons.chevron_right_rounded, color: _muted),
                      onTap: () => Navigator.push(
                        context,
                        MaterialPageRoute(builder: (_) => const InShortsFeedScreen(isBookmarksPage: true)),
                      ),
                    ),
                    const Divider(height: 1, color: Colors.white12),
                    ListTile(
                      leading: const Icon(Icons.privacy_tip_rounded, color: Color(0xFF10B981)),
                      title: const Text('Privacy & data',
                          style: TextStyle(color: Colors.white, fontSize: 15, fontWeight: FontWeight.bold)),
                      subtitle: const Text('What is stored and where', style: TextStyle(color: _muted, fontSize: 12.5)),
                      trailing: const Icon(Icons.chevron_right_rounded, color: _muted),
                      onTap: _showPrivacyPolicyDialog,
                    ),
                    const Divider(height: 1, color: Colors.white12),
                    ListTile(
                      leading: const Icon(Icons.info_outline_rounded, color: Color(0xFF93C5FD)),
                      title: const Text('About & legal',
                          style: TextStyle(color: Colors.white, fontSize: 15, fontWeight: FontWeight.bold)),
                      subtitle: const Text('AI summaries, YouTube notice, creator requests',
                          style: TextStyle(color: _muted, fontSize: 12.5)),
                      trailing: const Icon(Icons.chevron_right_rounded, color: _muted),
                      onTap: () => _showAboutDialog(provider.contactEmail),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _AddChannelDialog extends StatefulWidget {
  const _AddChannelDialog();

  @override
  State<_AddChannelDialog> createState() => _AddChannelDialogState();
}

class _AddChannelDialogState extends State<_AddChannelDialog> {
  final _controller = TextEditingController();
  bool _submitting = false;
  String? _error;

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final input = _controller.text.trim();
    if (input.isEmpty) {
      setState(() => _error = 'Enter a YouTube @handle, channel link or channel ID.');
      return;
    }
    setState(() {
      _submitting = true;
      _error = null;
    });
    try {
      final channel = await context.read<AppProvider>().addChannel(input);
      if (mounted) Navigator.pop(context, channel);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (_) {
      if (mounted) setState(() => _error = "Couldn't add that channel. Please try again.");
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      backgroundColor: const Color(0xFF1E2634),
      title: const Text('Add a YouTube channel', style: TextStyle(color: Colors.white)),
      content: TextField(
        controller: _controller,
        autofocus: true,
        enabled: !_submitting,
        keyboardType: TextInputType.url,
        autocorrect: false,
        textInputAction: TextInputAction.done,
        onSubmitted: (_) => _submit(),
        style: const TextStyle(color: Colors.white),
        decoration: InputDecoration(
          labelText: 'Channel @handle, link or ID',
          hintText: '@MKBHD or youtube.com/@MKBHD',
          labelStyle: const TextStyle(color: Color(0xFFB6BFCC)),
          hintStyle: const TextStyle(color: Color(0xFF8B95A5)),
          errorText: _error,
          errorMaxLines: 3,
          errorStyle: const TextStyle(color: Color(0xFFFCA5A5)),
          enabledBorder: const UnderlineInputBorder(borderSide: BorderSide(color: Colors.white38)),
          focusedBorder: const UnderlineInputBorder(borderSide: BorderSide(color: Color(0xFF60A5FA), width: 2)),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _submitting ? null : () => Navigator.pop(context),
          child: const Text('Cancel', style: TextStyle(color: Colors.white)),
        ),
        FilledButton(
          onPressed: _submitting ? null : _submit,
          style: FilledButton.styleFrom(backgroundColor: const Color(0xFF2563EB)),
          child: _submitting
              ? Semantics(
                  label: 'Adding channel',
                  child: const SizedBox(
                      width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white)),
                )
              : const Text('Add'),
        ),
      ],
    );
  }
}
