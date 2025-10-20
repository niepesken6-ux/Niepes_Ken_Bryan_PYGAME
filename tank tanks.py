
import pygame
import random
import math
import sys


# Simple stickman shooter with levels, barriers, colored effects and firing sound
# Player has higher max health than enemies

WIDTH, HEIGHT = 900, 600
FPS = 60

# Health values
PLAYER_MAX_HEALTH = 1000  # higher life bar for player (updated)
ENEMY_MAX_HEALTH = 100

# Colors
BG_COLOR = (30, 30, 40)
PLAYER_COLOR = (220, 220, 220)
ENEMY_COLOR = (200, 80, 80)
BULLET_COLOR = (255, 210, 50)
BARRIER_COLOR = (100, 110, 130)
HEALTH_BG = (80, 80, 80)
HEALTH_PLAYER = (50, 200, 50)
HEALTH_ENEMY = (200, 50, 50)

pygame.init()
import os
# By default open a windowed mode for easier testing. Use --fullscreen or set env var FULLSCREEN=1 to force fullscreen.
use_fullscreen = ('--fullscreen' in sys.argv) or (os.environ.get('FULLSCREEN') == '1')
flags = pygame.DOUBLEBUF
if use_fullscreen:
    flags |= pygame.FULLSCREEN
    screen = pygame.display.set_mode((0, 0), flags)
    WIDTH, HEIGHT = screen.get_size()
    print(f"Display mode: fullscreen {WIDTH}x{HEIGHT}")
else:
    # use a reasonable windowed size for debugging
    screen = pygame.display.set_mode((WIDTH, HEIGHT), flags)
    print(f"Display mode: windowed {WIDTH}x{HEIGHT}")
pygame.display.set_caption("SURVIVE TANKS - Top-Down Shooter")
clock = pygame.time.Clock()

# Setup mixer and generate a short gunshot sound using numpy if available, else fallback to beep
try:
    import numpy as np
    sample_rate = 44100
    t = np.linspace(0, 0.06, int(sample_rate * 0.06), False)
    # short sharp burst (sine + quick exponential decay)
    tone = 0.5 * np.sin(2 * np.pi * 1000 * t) * np.exp(-50 * t)
    # convert to 16-bit signed
    audio = np.int16(tone * 32767)
    shot_sound = pygame.sndarray.make_sound(audio)
except Exception:
    shot_sound = None

font = pygame.font.SysFont(None, 24)
explosions = []


class Barrier:
    def __init__(self, rect, style='brick'):
        self.rect = pygame.Rect(rect)
        self.style = style
        # pre-render a texture for this barrier to avoid per-frame randomness
        w, h = max(1, self.rect.w), max(1, self.rect.h)
        self.texture = pygame.Surface((w, h), flags=pygame.SRCALPHA)
        self._render_texture()

    def _render_texture(self):
        w, h = self.texture.get_size()
        base = BARRIER_COLOR
        if self.style == 'brick':
            # fill base
            self.texture.fill(base)
            # brick colors
            brick_color = tuple(min(255, c + 20) for c in base)
            mortar = tuple(max(0, c - 40) for c in base)
            bw, bh = 30, 14
            row = 0
            for y in range(0, h, bh):
                offset = 0 if (row % 2 == 0) else (bw // 2)
                for x in range(-offset, w, bw):
                    bx = x + offset
                    br = pygame.Rect(bx, y, bw, bh)
                    # clip to texture
                    br_clipped = br.clip(pygame.Rect(0, 0, w, h))
                    if br_clipped.width <= 0 or br_clipped.height <= 0:
                        continue
                    pygame.draw.rect(self.texture, brick_color, br_clipped)
                    # mortar lines (thin)
                    pygame.draw.rect(self.texture, mortar, br_clipped, 1)
                row += 1
        elif self.style == 'rock':
            # rock: base fill and draw deterministic small ellipses
            self.texture.fill(tuple(max(0, c - 20) for c in base))
            # deterministic pseudo-random using rect position
            seed = (self.rect.x * 73856093) ^ (self.rect.y * 19349663)
            rnd = random.Random(seed)
            for _ in range((w * h) // 300):
                rw = rnd.randint(8, 24)
                rh = rnd.randint(6, 18)
                rx = rnd.randint(0, max(0, w - rw))
                ry = rnd.randint(0, max(0, h - rh))
                color = (
                    max(0, base[0] - rnd.randint(0, 40)),
                    max(0, base[1] - rnd.randint(0, 40)),
                    max(0, base[2] - rnd.randint(0, 40)),
                )
                pygame.draw.ellipse(self.texture, color, (rx, ry, rw, rh))
        else:
            # fallback: solid
            self.texture.fill(base)

    def draw(self, surf):
        surf.blit(self.texture, (self.rect.x, self.rect.y))


class Bullet:
    def __init__(self, pos, vel, owner):
        self.pos = pygame.Vector2(pos)
        self.vel = pygame.Vector2(vel)
        self.radius = 4
        self.owner = owner  # 'player' or 'enemy'
        self.color = BULLET_COLOR
        self.piercing = False
        self.damage = 40

    def update(self, dt):
        self.pos += self.vel * dt

    def draw(self, surf):
        pygame.draw.circle(surf, self.color, (int(self.pos.x), int(self.pos.y)), self.radius)

    def get_rect(self):
        return pygame.Rect(self.pos.x - self.radius, self.pos.y - self.radius, self.radius * 2, self.radius * 2)


class Stickman:
    def __init__(self, x, y, color, max_health):
        self.pos = pygame.Vector2(x, y)
        self.color = color
        self.radius = 10
        self.speed = 160
        self.health = max_health
        self.max_health = max_health
        self.score = 0
        self.shoot_delay = 0.35
        self.time_since_shot = 0
        # passive ability slots: 1..4 -> None or one of 'heal','shield','bomb','barrage'
        self.passives = {1: None, 2: None, 3: None, 4: None}
        # barrage state
        self.barrage_until = 0
        self.barrage_last_shot = 0
        self.barrage_shot_count = 0
        # shield expiration (ms since pygame.time.get_ticks())
        self.shield_until = 0
        # facing direction (unit vector) used to orient top-down drawing and arms
        self.facing = pygame.Vector2(1, 0)
        # total player-fired shot counter (used to make every 5th shot special)
        self.shot_count = 0

    def draw(self, surf, aim_dir=None, show_health=True):
        # top-down tank: tracks, body, turret and barrel that points along facing
        pos = pygame.Vector2(int(self.pos.x), int(self.pos.y))
        body_w, body_h = 38, 26
        turret_r = 12
        barrel_len = 22

        # determine facing direction
        facing = getattr(self, 'facing', None)
        if (not facing or facing.length_squared() == 0) and aim_dir is not None:
            if aim_dir.length_squared() > 0:
                facing = aim_dir.normalize()
            else:
                facing = pygame.Vector2(1, 0)
        elif not facing:
            facing = pygame.Vector2(1, 0)

        # compute rotation angle for the tank (degrees)
        angle = -math.degrees(math.atan2(facing.y, facing.x))

        # draw tracks (rotate track surfaces with the tank angle so they align properly)
        right_offset = facing.rotate(90)
        left_offset = facing.rotate(-90)
        track_w, track_h = 8, body_h + 6
        rt_center = pos + right_offset * ((body_w // 2) + 2)
        lt_center = pos + left_offset * ((body_w // 2) + 2)
        # track surface
        track_surf = pygame.Surface((track_w, track_h), pygame.SRCALPHA)
        pygame.draw.rect(track_surf, (60, 60, 60), (0, 0, track_w, track_h))
        pygame.draw.rect(track_surf, (20, 20, 20), (0, 0, track_w, track_h), 2)
        # rotate to tank angle (add 90 deg so long axis of track aligns with tank facing)
        track_rot = pygame.transform.rotate(track_surf, angle + 90)
        rrect = track_rot.get_rect(center=(int(rt_center.x), int(rt_center.y)))
        lrect = track_rot.get_rect(center=(int(lt_center.x), int(lt_center.y)))
        surf.blit(track_rot, rrect.topleft)
        surf.blit(track_rot, lrect.topleft)

        # draw main body as rotated ellipse (approx by polygon)
        body_surf = pygame.Surface((body_w*2, body_h*2), pygame.SRCALPHA)
        pygame.draw.ellipse(body_surf, self.color, (body_w//2, body_h//2, body_w, body_h))
        pygame.draw.ellipse(body_surf, (0,0,0), (body_w//2, body_h//2, body_w, body_h), 2)
        body_rot = pygame.transform.rotate(body_surf, angle)
        br = body_rot.get_rect(center=(int(pos.x), int(pos.y)))
        surf.blit(body_rot, br.topleft)

        # draw turret
        turret_pos = pos
        pygame.draw.circle(surf, (40, 40, 40), (int(turret_pos.x), int(turret_pos.y)), turret_r + 2)
        pygame.draw.circle(surf, (200, 200, 200), (int(turret_pos.x), int(turret_pos.y)), turret_r)
        pygame.draw.circle(surf, (0,0,0), (int(turret_pos.x), int(turret_pos.y)), turret_r, 2)

        # draw barrel as a rectangle rotated to facing
        barrel_end = turret_pos + facing * (turret_r + barrel_len)
        # compute perpendicular for barrel thickness
        perp = facing.rotate(90) * 5
        p1 = turret_pos + perp
        p2 = turret_pos - perp
        p3 = barrel_end - perp
        p4 = barrel_end + perp
        pygame.draw.polygon(surf, (30,30,30), [(int(p1.x), int(p1.y)), (int(p2.x), int(p2.y)), (int(p3.x), int(p3.y)), (int(p4.x), int(p4.y))])
        pygame.draw.line(surf, (0,0,0), (int(turret_pos.x), int(turret_pos.y)), (int(barrel_end.x), int(barrel_end.y)), 3)

        if show_health:
            # health bar below the tank
            bar_w = 50
            bar_h = 6
            bx = int(pos.x - bar_w // 2)
            by = int(pos.y + body_h//1.5 + 10)
            pygame.draw.rect(surf, HEALTH_BG, (bx, by, bar_w, bar_h))
            ratio = max(self.health, 0) / self.max_health
            bar_color = HEALTH_PLAYER if self.max_health > ENEMY_MAX_HEALTH else HEALTH_ENEMY
            pygame.draw.rect(surf, bar_color, (bx, by, int(bar_w * ratio), bar_h))
            pygame.draw.rect(surf, (0, 0, 0), (bx, by, bar_w, bar_h), 1)

    def rect(self):
        return pygame.Rect(self.pos.x - 12, self.pos.y - 30, 24, 56)


class Enemy(Stickman):
    def __init__(self, x, y):
        super().__init__(x, y, ENEMY_COLOR, ENEMY_MAX_HEALTH)
        self.speed = 110
        self.shoot_delay = random.uniform(0.9, 1.8)

    def update_ai(self, player, bullets, barriers, dt):
        # simple AI: move toward player if line of sight, else wander
        dir_vec = (player.pos - self.pos)
        dist = dir_vec.length()
        if dist > 0:
            dir_vec /= dist
        # avoid barriers roughly
        self.pos += dir_vec * self.speed * dt

        # keep inside screen
        self.pos.x = max(20, min(WIDTH - 20, self.pos.x))
        self.pos.y = max(40, min(HEIGHT - 20, self.pos.y))
        # face toward player
        dir_face = (player.pos - self.pos)
        if dir_face.length_squared() > 0:
            self.facing = dir_face.normalize()

        self.time_since_shot += dt
        if self.time_since_shot >= self.shoot_delay and dist < 500:
            # shoot toward player
            self.time_since_shot = 0
            v = (player.pos - self.pos).normalize() * 500
            # enemy barrel tip offset (turret radius + barrel length)
            barrel_tip = self.pos + v.normalize() * (12 + 22)
            bullets.append(Bullet(barrel_tip, v, 'enemy'))


def spawn_enemies(n, barriers):
    enemies = []
    attempts = 0
    while len(enemies) < n and attempts < n * 50:
        attempts += 1
        x = random.randint(60, WIDTH - 60)
        y = random.randint(60, HEIGHT - 60)
        cand = Stickman(x, y, ENEMY_COLOR, ENEMY_MAX_HEALTH)
        rect = cand.rect()
        ok = True
        for b in barriers:
            if rect.colliderect(b.rect):
                ok = False
                break
        if ok and (x < 200 or x > WIDTH - 200 or y < 150 or y > HEIGHT - 150):
            enemies.append(Enemy(x, y))
    return enemies


def create_barriers(layout_index=0):
    # Several preset maze layouts. We pick one based on layout_index so the maze
    # can change every N levels.
    presets = []

    # layout 0: walls + corridors (border walls + interior corridors)
    # uses WIDTH/HEIGHT so it adapts to fullscreen size
    # We'll build corridors but leave a central gap so the player has paths.
    p0 = []
    # outer border (keep as brick)
    p0.append(((0, 0, WIDTH, 20), 'brick'))
    p0.append(((0, HEIGHT - 20, WIDTH, 20), 'brick'))
    p0.append(((0, 0, 20, HEIGHT), 'brick'))
    p0.append(((WIDTH - 20, 0, 20, HEIGHT), 'brick'))

    # shorter, sparser central vertical segments to open the map
    corridor_top = 120
    corridor_bottom = HEIGHT - 120
    gap_h = 100
    gap_y = HEIGHT // 2 - gap_h // 2
    xs = [WIDTH // 3 - 10, 2 * WIDTH // 3 - 10]
    for x_left in xs:
        # make short top and bottom segments instead of long continuous walls
        top_h = max(0, gap_y - corridor_top)
        top_h = min(top_h, 160)  # cap length
        if top_h > 12:
            p0.append(((x_left, corridor_top, 20, top_h), 'rock'))
        bottom_y = gap_y + gap_h
        bottom_h = max(0, corridor_bottom - bottom_y)
        bottom_h = min(bottom_h, 160)
        if bottom_h > 12:
            p0.append(((x_left, bottom_y, 20, bottom_h), 'rock'))

    # shorter horizontal connectors near center, leave larger gaps for movement
    conn_y = HEIGHT // 2 - 10
    gap_xs = [x + 10 for x in xs]
    left_w = max(20, gap_xs[0] - 160)
    if left_w > 20:
        p0.append(((120, conn_y, left_w, 20), 'brick'))
    right_x = gap_xs[0] + 60
    right_w = max(20, WIDTH - right_x - 160)
    if right_w > 20:
        p0.append(((right_x, conn_y, right_w, 20), 'brick'))
    presets.append(p0)

    # layout 1: more horizontal bars
    p1 = [
        ((0, 200, 300, 20), 'brick'),
        ((350, 100, 300, 20), 'brick'),
        ((700, 250, 200, 20), 'rock'),
        ((150, 400, 500, 20), 'brick'),
    ]
    presets.append(p1)

    # layout 2: central maze
    p2 = [
        ((220, 120, 20, 300), 'rock'),
        ((340, 80, 20, 300), 'rock'),
        ((460, 120, 20, 300), 'rock'),
        ((580, 80, 20, 300), 'rock'),
        ((340, 360, 260, 20), 'brick'),
        ((80, 260, 140, 20), 'brick'),
    ]
    presets.append(p2)

    # layout 3: scattered blocks
    p3 = [
        ((120, 80, 120, 20), 'brick'),
        ((300, 180, 20, 220), 'rock'),
        ((440, 60, 160, 20), 'brick'),
        ((640, 300, 20, 200), 'rock'),
        ((80, 380, 220, 20), 'brick'),
    ]
    presets.append(p3)

    # select layout
    idx = layout_index % len(presets)
    bs = []
    for entry in presets[idx]:
        if isinstance(entry, tuple) and len(entry) == 2 and isinstance(entry[1], str):
            rect, style = entry
            bs.append(Barrier(rect, style))
        else:
            bs.append(Barrier(entry))

    # some always-present obstacles (shortened to be less blocking)
    bs.append(Barrier((720, 60, 20, 160), 'rock'))
    bs.append(Barrier((40, 320, 80, 20), 'brick'))

    return bs


def line_of_sight(a, b, barriers):
    # Check if the line from a to b intersects any barrier rect
    for barrier in barriers:
        if barrier.rect.clipline((a.x, a.y, b.x, b.y)):
            return False
    return True


def main():
    player = Stickman(120, 300, PLAYER_COLOR, PLAYER_MAX_HEALTH)
    barriers = create_barriers(0)
    level = 1
    enemies = spawn_enemies(level, barriers)
    bullets = []

    # track when the player started the run to show elapsed time on game over
    start_time = None

    # Aim tracking (remember last mouse position)
    aim_pos = pygame.Vector2(player.pos.x + 100, player.pos.y)

    running = True
    paused = False
    started = False  # show "Tap to start" until user clicks or presses a key

    while running:
        dt = clock.tick(FPS) / 1000.0
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            # If game hasn't started yet, only pressing A will start it
            if not started:
                if event.type == pygame.KEYDOWN:
                    # O starts the game
                    if event.key == pygame.K_o:
                        started = True
                        paused = False
                        player.time_since_shot = player.shoot_delay
                        # set the start time when the player begins
                        start_time = pygame.time.get_ticks()
                        continue
                # ignore all other events until A is pressed
                continue
            elif event.type == pygame.MOUSEMOTION:
                # update aim position when mouse moves
                aim_pos = pygame.Vector2(event.pos)

                # passive box click: clicking a top box (1..4) activates that passive if present
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and started and not paused:
                    mx, my = event.pos
                    # passives drawn at top center; compute 4 boxes
                    total_w = 420
                    bx0 = WIDTH//2 - total_w//2
                    for i in range(4):
                        rect = pygame.Rect(bx0 + i * 105, 6, 100, 40)
                        if rect.collidepoint(mx, my):
                            slot = i + 1
                            pv = player.passives.get(slot)
                            if pv:
                                now = pygame.time.get_ticks()
                                if pv == 'heal':
                                    player.health = min(player.max_health, player.health + int(player.max_health * 0.25))
                                elif pv == 'shield':
                                    player.shield_until = now + 5000
                                elif pv == 'bomb':
                                    explode_radius = 150
                                    for en in enemies[:]:
                                        if (en.pos - player.pos).length() <= explode_radius:
                                            enemies.remove(en)
                                            player.score += 10
                                    bullets.append(Bullet(player.pos, pygame.Vector2(0, 0), 'bomb'))
                                elif pv == 'barrage':
                                    player.barrage_until = now + 5000
                                    player.barrage_last_shot = 0
                                    player.barrage_shot_count = 0
                                player.passives[slot] = None
                            break


            # mouse clicks no longer fire (keyboard directional firing is used)
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and not paused and started:
                # intentionally ignore mouse firing; use keyboard directions instead
                pass

            # removed FIRE button mouse-up handling (no on-screen fire button anymore)

            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_p:
                    # P toggles pause/resume
                    paused = not paused
                    if not paused:
                        player.time_since_shot = player.shoot_delay
                elif event.key == pygame.K_l:
                    # L quits immediately
                    running = False
                if event.key == pygame.K_r:
                    # R reserved (no-op) — restart at game over only
                    pass
                # keys 1-4 activate corresponding passive slot
                if event.key in (pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4) and started and not paused:
                    slot = {pygame.K_1:1, pygame.K_2:2, pygame.K_3:3, pygame.K_4:4}[event.key]
                    pv = player.passives.get(slot)
                    if pv:
                        now = pygame.time.get_ticks()
                        if pv == 'heal':
                            player.health = min(player.max_health, player.health + int(player.max_health * 0.25))
                        elif pv == 'shield':
                            player.shield_until = now + 5000
                        elif pv == 'bomb':
                            explode_radius = 130
                            for en in enemies[:]:
                                if (en.pos - player.pos).length() <= explode_radius:
                                    enemies.remove(en)
                                    player.score += 10
                            bullets.append(Bullet(player.pos, pygame.Vector2(0, 0), 'bomb'))
                        elif pv == 'barrage':
                            player.barrage_until = now + 5000
                            player.barrage_last_shot = 0
                            player.barrage_shot_count = 0
                        player.passives[slot] = None
                if event.key == pygame.K_SPACE and not paused:
                    # fire toward current aim position using spacebar (respect cooldown)
                    if player.time_since_shot >= player.shoot_delay:
                        dirv = aim_pos - player.pos
                        if dirv.length() != 0:
                            vel = dirv.normalize() * 700
                            # spawn bullet at barrel tip (turret radius ~12 + barrel length ~22)
                            barrel_tip = player.pos + dirv.normalize() * (12 + 22)
                            b = Bullet(barrel_tip, vel, 'player')
                            # player shot bookkeeping
                            player.shot_count = getattr(player, 'shot_count', 0) + 1
                            if player.shot_count % 5 == 0:
                                b.piercing = True
                                b.damage = int(b.damage * 0.5)
                                b.radius = 6
                                b.color = (50, 230, 220)
                            bullets.append(b)
                            # set facing toward fired direction
                            player.facing = dirv.normalize()
                            player.time_since_shot = 0
                            if shot_sound:
                                try:
                                    shot_sound.play()
                                except Exception:
                                    pass
                # directional firing using specific keys (8 directions) per your new layout
                # E => Up (0, -1)
                # R => Up-Right (1, -1)
                # F => Right (1, 0)
                # V => Down-Right (1, 1)
                # C => Down (0, 1)
                # X => Down-Left (-1, 1)
                # S => Left (-1, 0)
                # W => Up-Left (-1, -1)
                dir_map = {
                    pygame.K_e: pygame.Vector2(0, -1),
                    pygame.K_r: pygame.Vector2(1, -1),
                    pygame.K_f: pygame.Vector2(1, 0),
                    pygame.K_v: pygame.Vector2(1, 1),
                    pygame.K_c: pygame.Vector2(0, 1),
                    pygame.K_x: pygame.Vector2(-1, 1),
                    pygame.K_s: pygame.Vector2(-1, 0),
                    pygame.K_w: pygame.Vector2(-1, -1),
                }
                if event.key in dir_map and not paused and started:
                    if player.time_since_shot >= player.shoot_delay:
                        dv = dir_map[event.key]
                        if dv.length() > 0:
                            dv = dv.normalize()
                            vel = dv * 700
                            barrel_tip = player.pos + dv.normalize() * (12 + 22)
                            b = Bullet(barrel_tip, vel, 'player')
                            # player shot bookkeeping
                            player.shot_count = getattr(player, 'shot_count', 0) + 1
                            if player.shot_count % 5 == 0:
                                b.piercing = True
                                b.damage = int(b.damage * 0.5)
                                b.radius = 6
                                b.color = (50, 230, 220)
                            bullets.append(b)
                            # set facing toward fired direction
                            player.facing = dv
                            player.time_since_shot = 0
                            if shot_sound:
                                try:
                                    shot_sound.play()
                                except Exception:
                                    pass

            # if paused, allow clicking or pressing P to resume
            if paused and event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                paused = False
                player.time_since_shot = player.shoot_delay

        # Only update game objects when the game has started and is not paused
        if started and not paused:

            # update player shot timer (used to enforce shoot_delay)
            player.time_since_shot += dt

            # barrage auto-fire handling (if active)
            now_ms = pygame.time.get_ticks()
            if getattr(player, 'barrage_until', 0) > now_ms:
                # fire rapidly: every 80ms
                if player.barrage_last_shot == 0 or now_ms - player.barrage_last_shot >= 80:
                    fv = player.facing if player.facing.length_squared() > 0 else pygame.Vector2(0, -1)
                    fv = fv.normalize()
                    barrel_tip = player.pos + fv * (12 + 22)
                    vel = fv * 900
                    b = Bullet(barrel_tip, vel, 'player')
                    player.barrage_shot_count += 1
                    # count toward global player shot counter as well
                    player.shot_count = getattr(player, 'shot_count', 0) + 1
                    if player.shot_count % 5 == 0:
                        b.piercing = True
                        b.damage = int(b.damage * 0.5)
                        b.radius = 6
                        b.color = (50, 230, 220)
                    bullets.append(b)
                    player.barrage_last_shot = now_ms

            # input: movement only via arrow keys (W/A/S/D and firing keys won't move)
            keys = pygame.key.get_pressed()
            mv = pygame.Vector2(0, 0)
            if keys[pygame.K_UP]:
                mv.y = -1
            if keys[pygame.K_DOWN]:
                mv.y = 1
            if keys[pygame.K_LEFT]:
                mv.x = -1
            if keys[pygame.K_RIGHT]:
                mv.x = 1
            if mv.length() > 0:
                mv = mv.normalize()
                player.pos += mv * player.speed * dt

            # keep inside
            player.pos.x = max(20, min(WIDTH - 20, player.pos.x))
            player.pos.y = max(40, min(HEIGHT - 20, player.pos.y))

            # update enemies
            for e in enemies:
                e.update_ai(player, bullets, barriers, dt)

            # update bullets
            for b in bullets[:]:
                b.update(dt)
                # bomb marker: when owner == 'bomb' we trigger a short explosion immediately
                if b.owner == 'bomb':
                    explode_radius = 130
                    # destroy nearby enemies
                    for en in enemies[:]:
                        if (en.pos - b.pos).length() <= explode_radius:
                            enemies.remove(en)
                            player.score += 10
                    if b in bullets:
                        bullets.remove(b)
                    explosions.append({'pos': pygame.Vector2(b.pos), 'radius': explode_radius, 'time': pygame.time.get_ticks()})
                    continue

                # remove if out of screen
                if b.pos.x < -50 or b.pos.x > WIDTH + 50 or b.pos.y < -50 or b.pos.y > HEIGHT + 50:
                    if b in bullets:
                        bullets.remove(b)
                    continue

                # check collision with barriers
                br = b.get_rect()
                hit_bar = False
                for bar in barriers:
                    if br.colliderect(bar.rect):
                        if b in bullets:
                            bullets.remove(b)
                        hit_bar = True
                        break
                if hit_bar:
                    continue

                # collision with enemies
                if b.owner == 'player':
                    hit_any = False
                    for en in enemies[:]:
                        if br.colliderect(en.rect()):
                            en.health -= getattr(b, 'damage', 40)
                            hit_any = True
                            if not getattr(b, 'piercing', False):
                                if b in bullets:
                                    bullets.remove(b)
                            break
                    # remove dead enemies
                    for en in enemies[:]:
                        if en.health <= 0:
                            enemies.remove(en)
                            player.score += 10
                    continue
                elif b.owner == 'enemy':
                    if br.colliderect(player.rect()):
                        # if shield active, ignore damage
                        if pygame.time.get_ticks() >= getattr(player, 'shield_until', 0):
                            player.health -= 25
                        if b in bullets:
                            bullets.remove(b)
                    continue

            # level up when all enemies dead
            if not enemies:
                level += 1
                # grant a passive every level
                if True:
                    choices = ['heal', 'shield', 'bomb', 'barrage']
                    free_slots = [s for s, v in player.passives.items() if v is None]
                    if free_slots:
                        slot = random.choice(free_slots)
                        player.passives[slot] = random.choice(choices)

                # change maze every 5 levels and slightly randomize barrier positions
                if (level - 1) % 5 == 0:
                    # pick a new layout index based on level
                    layout_idx = (level // 5) - 1
                    barriers = create_barriers(layout_idx)
                    # jitter barriers a bit to change positions while keeping them on-screen
                    for b in barriers:
                        # only jitter interior barriers (not outer borders)
                        if 30 < b.rect.x < WIDTH - 50 and 30 < b.rect.y < HEIGHT - 50:
                            dx = random.randint(-40, 40)
                            dy = random.randint(-30, 30)
                            b.rect.x = max(20, min(WIDTH - b.rect.w - 20, b.rect.x + dx))
                            b.rect.y = max(30, min(HEIGHT - b.rect.h - 20, b.rect.y + dy))
                enemies = spawn_enemies(level, barriers)
                # heal player a bit on level up
                player.health = min(player.max_health, player.health + 40)
        else:
            # when not started or paused, still tick the shot timer slowly to avoid instant-fire exploit on resume
            player.time_since_shot = min(player.shoot_delay, player.time_since_shot + dt)

        # draw
        screen.fill(BG_COLOR)

        for bar in barriers:
            bar.draw(screen)

        # draw bullets with glow
        # draw bullets and handle explosion visuals
        for b in bullets:
            # glow effect: stronger/more colorful for piercing bullets
            if getattr(b, 'piercing', False):
                # piercing bullets get a cyan-orange glow
                for i in range(5, 0, -1):
                    alpha = 90 - i * 12
                    glow_col = (50, 230, 220, max(10, alpha))
                    surf = pygame.Surface((b.radius * 4 + i * 4, b.radius * 4 + i * 4), pygame.SRCALPHA)
                    pygame.draw.circle(surf, glow_col, (surf.get_width()//2, surf.get_height()//2), b.radius + i * 2)
                    screen.blit(surf, (b.pos.x - surf.get_width()//2, b.pos.y - surf.get_height()//2))
            else:
                for i in range(3, 0, -1):
                    pygame.draw.circle(screen, (255, 220, 120, 30), (int(b.pos.x), int(b.pos.y)), b.radius + i * 2)
            b.draw(screen)

        # draw active explosions (recent ones within 400ms)
        if 'explosions' in globals():
            now = pygame.time.get_ticks()
            for ex in explosions[:]:
                age = now - ex['time']
                if age > 400:
                    explosions.remove(ex)
                    continue
                alpha = int(200 * (1 - age / 400))
                surf = pygame.Surface((ex['radius'] * 2, ex['radius'] * 2), pygame.SRCALPHA)
                pygame.draw.circle(surf, (255, 60, 60, alpha), (ex['radius'], ex['radius']), ex['radius'])
                screen.blit(surf, (ex['pos'].x - ex['radius'], ex['pos'].y - ex['radius']))

        for en in enemies:
            en.draw(screen)

        # compute aim direction for player drawing (space uses aim_pos, else use facing)
        aim_dir = None
        if isinstance(aim_pos, pygame.Vector2):
            aim_dir = (aim_pos - player.pos)
        player.draw(screen, aim_dir=aim_dir)

    # optional small aim indicator at last known aim position
        pygame.draw.circle(screen, (255,180,100), (int(aim_pos.x), int(aim_pos.y)), 4)

        # HUD
        txt = font.render(f"Level: {level}  Enemies: {len(enemies)}  Score: {player.score}", True, (200, 200, 200))
        screen.blit(txt, (12, 8))

        # Passive HUD boxes (top-center) - 4 slots
        total_w = 420
        bx0 = WIDTH//2 - total_w//2
        for i in range(4):
            rect = pygame.Rect(bx0 + i * 105, 6, 100, 40)
            pygame.draw.rect(screen, (40, 40, 60), rect)
            pygame.draw.rect(screen, (200, 200, 200), rect, 2)
            pv = player.passives.get(i+1)
            if pv is None:
                ptext = f"{i+1}: Empty"
            else:
                label = '??'
                if pv == 'heal':
                    label = 'Heal'
                elif pv == 'shield':
                    label = 'Shield'
                elif pv == 'bomb':
                    label = 'Bomb'
                elif pv == 'barrage':
                    label = 'Barrage'
                ptext = f"{i+1}: {label}"
            ptxt = font.render(ptext, True, (220, 220, 220))
            screen.blit(ptxt, (rect.x + 6, rect.y + 10))

        # shield indicator around player
        if pygame.time.get_ticks() < getattr(player, 'shield_until', 0):
            # pulsing shield circle
            t = (pygame.time.get_ticks() % 600) / 600.0
            r = int(18 + 6 * math.sin(t * math.pi * 2))
            s = pygame.Surface((r * 2, r * 2), pygame.SRCALPHA)
            pygame.draw.circle(s, (80, 200, 255, 80), (r, r), r)
            screen.blit(s, (player.pos.x - r, player.pos.y - r))

        # draw player big health bar at top-left as requested (high life bar for player)
        ph_w = 300
        ph_h = 20
        pygame.draw.rect(screen, HEALTH_BG, (12, HEIGHT - ph_h - 12, ph_w, ph_h))
        ratio = max(0, player.health) / player.max_health
        pygame.draw.rect(screen, HEALTH_PLAYER, (12, HEIGHT - ph_h - 12, int(ph_w * ratio), ph_h))
        pygame.draw.rect(screen, (0,0,0), (12, HEIGHT - ph_h - 12, ph_w, ph_h), 2)
        ph_txt = font.render(f"Player HP: {int(player.health)}/{player.max_health}", True, (255, 255, 255))
        screen.blit(ph_txt, (18, HEIGHT - ph_h - 10))

        # ---- collision resolution for player (axis-separated) ----
        # ensure player does not overlap barriers: simple approach - if overlapping, push back
        def resolve_entity_vs_barriers(entity):
            # entity has .pos and rect() method returning a pygame.Rect
            r = entity.rect()
            for bar in barriers:
                if r.colliderect(bar.rect):
                    # move entity out along smallest overlap axis
                    overlap = r.clip(bar.rect)
                    if overlap.width < overlap.height:
                        # adjust x
                        if r.centerx < bar.rect.centerx:
                            entity.pos.x -= overlap.width
                        else:
                            entity.pos.x += overlap.width
                    else:
                        # adjust y
                        if r.centery < bar.rect.centery:
                            entity.pos.y -= overlap.height
                        else:
                            entity.pos.y += overlap.height
                    # update rect for subsequent checks
                    r = entity.rect()

        # resolve player collisions
        resolve_entity_vs_barriers(player)

        # also ensure enemies don't pass through barriers
        for e in enemies:
            resolve_entity_vs_barriers(e)

        # Start screen overlay
        if not started:
            overlay = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
            overlay.fill((0, 0, 0, 160))
            screen.blit(overlay, (0, 0))
            big = pygame.font.SysFont(None, 64)
            start_txt = big.render("PRESS O TO START", True, (255, 255, 255))
            st_rect = start_txt.get_rect(center=(WIDTH // 2, HEIGHT // 2))
            screen.blit(start_txt, st_rect)
            pygame.display.flip()
            # wait a short moment to avoid busy-looping until user interacts
            clock.tick(10)
            continue

        # Paused overlay
        if paused:
            overlay = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
            overlay.fill((0, 0, 0, 160))
            screen.blit(overlay, (0, 0))
            big = pygame.font.SysFont(None, 48)
            p_txt = big.render("PAUSED - Tap or press P to resume", True, (255, 255, 255))
            p_rect = p_txt.get_rect(center=(WIDTH // 2, HEIGHT // 2))
            screen.blit(p_txt, p_rect)
            pygame.display.flip()
            clock.tick(10)
            continue

        # game over
        if player.health <= 0:
            # compute elapsed time
            elapsed_ms = 0
            if start_time is not None:
                elapsed_ms = pygame.time.get_ticks() - start_time
            elapsed_s = int(elapsed_ms / 1000)
            mins = elapsed_s // 60
            secs = elapsed_s % 60

            over_txt = font.render("You died! Press O to restart", True, (255, 50, 50))
            stats_txt = font.render(f"Score: {player.score}  Level reached: {level}  Time: {mins}m {secs}s", True, (255, 255, 255))
            screen.blit(over_txt, (WIDTH // 2 - 140, HEIGHT // 2 - 20))
            screen.blit(stats_txt, (WIDTH // 2 - 180, HEIGHT // 2 + 10))
            pygame.display.flip()
            # wait for user to press Z or quit
            waiting = True
            while waiting:
                for ev in pygame.event.get():
                    if ev.type == pygame.QUIT:
                        waiting = False
                        running = False
                    elif ev.type == pygame.KEYDOWN and ev.key == pygame.K_o:
                        waiting = False
                        # reset
                        player = Stickman(120, 300, PLAYER_COLOR, PLAYER_MAX_HEALTH)
                        level = 1
                        barriers = create_barriers(0)
                        enemies = spawn_enemies(level, barriers)
                        bullets = []
                        start_time = None
                clock.tick(15)

        pygame.display.flip()

    pygame.quit()
    sys.exit()


if __name__ == '__main__':
    main()
