
import os
from contextlib import contextmanager

import psycopg2
from psycopg2.extras import RealDictCursor
from flask import Flask, render_template, request, redirect, url_for, abort

app = Flask(__name__)


@contextmanager
def database():
    conn = psycopg2.connect(
        dbname=os.getenv('DB_NAME', 'movie_watchlist'),
        user=os.getenv('DB_USER', 'postgres'),
        password=os.getenv('DB_PASSWORD', ''),
        host=os.getenv('DB_HOST', 'localhost'),
        port=os.getenv('DB_PORT', '5432')
    )

    try:
        with conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                yield cur
    finally:
        conn.close()


def next_id(cur, table, column):
    cur.execute(f'LOCK TABLE {table} IN SHARE ROW EXCLUSIVE MODE')
    cur.execute(f'SELECT COALESCE(MAX({column}), 0) + 1 AS id FROM {table}')
    return cur.fetchone()['id']


def selected_user(cur, source):
    user_id = source.get('user_id', 1, type=int)

    cur.execute(
        'SELECT user_id FROM users WHERE user_id = %s',
        (user_id,)
    )

    if not cur.fetchone():
        abort(400, 'Invalid demo user.')

    return user_id


@app.get('/')
def home():
    tab = request.args.get('tab', 'movies')

    if tab not in ('movies', 'watchlists', 'ratings', 'statistics'):
        tab = 'movies'

    search = request.args.get('search', '').strip()
    genre = request.args.get('genre', 0, type=int)
    sort = request.args.get('sort', 'title')

    # Available movie sorting options
    sort_options = {
        'title': 'm.title ASC',
        'highest': 'avg_rating DESC NULLS LAST, m.title ASC',
        'lowest': 'avg_rating ASC NULLS LAST, m.title ASC',
        'newest': 'm.release_year DESC NULLS LAST, m.title ASC',
        'oldest': 'm.release_year ASC NULLS LAST, m.title ASC'
    }

    if sort not in sort_options:
        sort = 'title'

    order_by = sort_options[sort]

    with database() as cur:
        user_id = selected_user(cur, request.args)

        # Get demo users
        cur.execute(
            'SELECT user_id, username FROM users ORDER BY user_id'
        )
        users = cur.fetchall()

        # Get available genres
        cur.execute(
            'SELECT genre_id, genre_name FROM genre ORDER BY genre_name'
        )
        genres = cur.fetchall()

        # Get watchlists for the selected user
        cur.execute('''
            SELECT watchlist_id, name
            FROM watchlist
            WHERE user_id = %s
            ORDER BY name
        ''', (user_id,))

        watchlists = cur.fetchall()

        # Search, filter and sort movies
        cur.execute(f'''
            SELECT m.movie_id, m.title, m.release_year,
                   m.runtime, g.genre_name,
                   ROUND(AVG(r.rating_value), 1) AS avg_rating
            FROM movie m
            LEFT JOIN genre g ON g.genre_id = m.genre_id
            LEFT JOIN rating r ON r.movie_id = m.movie_id
            WHERE m.title ILIKE %s
              AND (%s = 0 OR m.genre_id = %s)
            GROUP BY m.movie_id, m.title, m.release_year,
                     m.runtime, g.genre_name
            ORDER BY {order_by}
        ''', ('%' + search + '%', genre, genre))

        movies = cur.fetchall()

        # Get watchlist items
        cur.execute('''
            SELECT wi.watchlist_item_id, wi.watchlist_id,
                   m.title, m.release_year, g.genre_name
            FROM watchlist_item wi
            JOIN watchlist w
                ON w.watchlist_id = wi.watchlist_id
            JOIN movie m
                ON m.movie_id = wi.movie_id
            LEFT JOIN genre g
                ON g.genre_id = m.genre_id
            WHERE w.user_id = %s
            ORDER BY m.title
        ''', (user_id,))

        items = cur.fetchall()

        # Get ratings for the selected user
        cur.execute('''
            SELECT r.rating_id, r.rating_value,
                   m.title, m.movie_id
            FROM rating r
            JOIN movie m ON m.movie_id = r.movie_id
            WHERE r.user_id = %s
            ORDER BY m.title
        ''', (user_id,))

        ratings = cur.fetchall()

        # Average ratings by genre
        cur.execute('''
            SELECT g.genre_name,
                   COUNT(r.rating_id) AS num_ratings,
                   ROUND(AVG(r.rating_value), 2) AS avg_rating
            FROM genre g
            JOIN movie m ON m.genre_id = g.genre_id
            JOIN rating r ON r.movie_id = m.movie_id
            GROUP BY g.genre_name
            ORDER BY avg_rating DESC, g.genre_name
        ''')

        stats = cur.fetchall()

        dashboard = {}
        top_movies = []
        popular_movies = []
        genre_stats = []

        # Statistics dashboard
        if tab == 'statistics':

            # Overall database statistics
            cur.execute('''
                SELECT
                    (SELECT COUNT(*) FROM movie) AS total_movies,
                    (SELECT COUNT(*) FROM users) AS total_users,
                    (SELECT COUNT(*) FROM rating) AS total_ratings,
                    (SELECT COUNT(*) FROM watchlist) AS total_watchlists,
                    (SELECT COUNT(*) FROM genre) AS total_genres,
                    (SELECT ROUND(AVG(rating_value), 2)
                     FROM rating) AS overall_rating
            ''')

            dashboard = cur.fetchone()

            # Top five highest-rated movies
            cur.execute('''
                SELECT m.title,
                       m.release_year,
                       COUNT(r.rating_id) AS rating_count,
                       ROUND(AVG(r.rating_value), 2) AS avg_rating
                FROM movie m
                JOIN rating r ON r.movie_id = m.movie_id
                GROUP BY m.movie_id, m.title, m.release_year
                ORDER BY avg_rating DESC,
                         rating_count DESC,
                         m.title ASC
                LIMIT 5
            ''')

            top_movies = cur.fetchall()

            # Movies appearing in the most watchlists
            cur.execute('''
                SELECT m.title,
                       m.release_year,
                       COUNT(DISTINCT wi.watchlist_id) AS watchlist_count
                FROM movie m
                JOIN watchlist_item wi
                    ON wi.movie_id = m.movie_id
                GROUP BY m.movie_id, m.title, m.release_year
                ORDER BY watchlist_count DESC, m.title ASC
                LIMIT 5
            ''')

            popular_movies = cur.fetchall()

            # Statistics for each genre
            cur.execute('''
                SELECT g.genre_name,
                       COUNT(DISTINCT m.movie_id) AS movie_count,
                       COUNT(r.rating_id) AS rating_count,
                       ROUND(AVG(r.rating_value), 2) AS avg_rating
                FROM genre g
                LEFT JOIN movie m
                    ON m.genre_id = g.genre_id
                LEFT JOIN rating r
                    ON r.movie_id = m.movie_id
                GROUP BY g.genre_id, g.genre_name
                ORDER BY avg_rating DESC NULLS LAST,
                         g.genre_name ASC
            ''')

            genre_stats = cur.fetchall()

    return render_template(
        'index.html',
        tab=tab,
        users=users,
        user_id=user_id,
        genres=genres,
        genre=genre,
        search=search,
        sort=sort,
        movies=movies,
        watchlists=watchlists,
        items=items,
        ratings=ratings,
        stats=stats,
        dashboard=dashboard,
        top_movies=top_movies,
        popular_movies=popular_movies,
        genre_stats=genre_stats,
        notice=request.args.get('notice', '')
    )


def go(user_id, tab, notice):
    return redirect(
        url_for(
            'home',
            user_id=user_id,
            tab=tab,
            notice=notice
        )
    )


@app.post('/watchlist/create')
def create_watchlist():
    name = request.form.get('name', '').strip()

    if not name or len(name) > 50:
        abort(
            400,
            'Enter a watchlist name between 1 and 50 characters.'
        )

    with database() as cur:
        user_id = selected_user(cur, request.form)

        watchlist_id = next_id(
            cur, 'watchlist', 'watchlist_id'
        )

        cur.execute(
            'INSERT INTO watchlist VALUES (%s, %s, %s)',
            (watchlist_id, user_id, name)
        )

        cur.execute('''
            INSERT INTO creates (user_id, watchlist_id)
            VALUES (%s, %s)
        ''', (user_id, watchlist_id))

    return go(user_id, 'watchlists', 'Watchlist created.')


@app.post('/watchlist/add')
def add_movie():
    movie_id = request.form.get('movie_id', type=int)
    watchlist_id = request.form.get('watchlist_id', type=int)

    with database() as cur:
        user_id = selected_user(cur, request.form)

        cur.execute('''
            SELECT watchlist_id
            FROM watchlist
            WHERE watchlist_id = %s AND user_id = %s
        ''', (watchlist_id, user_id))

        if not cur.fetchone():
            abort(400, 'Invalid watchlist.')

        cur.execute(
            'SELECT movie_id FROM movie WHERE movie_id = %s',
            (movie_id,)
        )

        if not cur.fetchone():
            abort(400, 'Invalid movie.')

        item_id = next_id(
            cur, 'watchlist_item', 'watchlist_item_id'
        )

        cur.execute('''
            SELECT watchlist_item_id
            FROM watchlist_item
            WHERE watchlist_id = %s AND movie_id = %s
        ''', (watchlist_id, movie_id))

        if cur.fetchone():
            return go(
                user_id,
                'watchlists',
                'Movie is already in this watchlist.'
            )

        cur.execute(
            'INSERT INTO watchlist_item VALUES (%s, %s, %s)',
            (item_id, watchlist_id, movie_id)
        )

        cur.execute('''
            INSERT INTO contains_item
                (watchlist_id, watchlist_item_id)
            VALUES (%s, %s)
        ''', (watchlist_id, item_id))

        cur.execute('''
            INSERT INTO item_of (watchlist_item_id, movie_id)
            VALUES (%s, %s)
        ''', (item_id, movie_id))

    return go(
        user_id,
        'watchlists',
        'Movie added to watchlist.'
    )


@app.post('/watchlist/remove')
def remove_movie():
    item_id = request.form.get('item_id', type=int)

    with database() as cur:
        user_id = selected_user(cur, request.form)

        cur.execute('''
            SELECT wi.watchlist_item_id
            FROM watchlist_item wi
            JOIN watchlist w
                ON w.watchlist_id = wi.watchlist_id
            WHERE wi.watchlist_item_id = %s
              AND w.user_id = %s
            FOR UPDATE OF wi
        ''', (item_id, user_id))

        if not cur.fetchone():
            abort(400, 'Invalid watchlist item.')

        cur.execute(
            'DELETE FROM contains_item WHERE watchlist_item_id = %s',
            (item_id,)
        )

        cur.execute(
            'DELETE FROM item_of WHERE watchlist_item_id = %s',
            (item_id,)
        )

        cur.execute(
            'DELETE FROM watchlist_item WHERE watchlist_item_id = %s',
            (item_id,)
        )

    return go(
        user_id,
        'watchlists',
        'Movie removed from watchlist.'
    )


@app.post('/rating/save')
def save_rating():
    movie_id = request.form.get('movie_id', type=int)
    value = request.form.get('rating_value', type=int)

    if value not in range(1, 6):
        abort(400, 'Rating must be between 1 and 5.')

    with database() as cur:
        user_id = selected_user(cur, request.form)

        cur.execute(
            'SELECT movie_id FROM movie WHERE movie_id = %s',
            (movie_id,)
        )

        if not cur.fetchone():
            abort(400, 'Invalid movie.')

        rating_id = next_id(cur, 'rating', 'rating_id')

        cur.execute('''
            SELECT rating_id
            FROM rating
            WHERE user_id = %s AND movie_id = %s
            ORDER BY rating_id
            LIMIT 1
        ''', (user_id, movie_id))

        existing = cur.fetchone()

        if existing:
            cur.execute('''
                UPDATE rating
                SET rating_value = %s
                WHERE rating_id = %s
            ''', (value, existing['rating_id']))

            notice = 'Rating updated.'

        else:
            cur.execute(
                'INSERT INTO rating VALUES (%s, %s, %s, %s)',
                (rating_id, user_id, movie_id, value)
            )

            cur.execute('''
                INSERT INTO makes (user_id, rating_id)
                VALUES (%s, %s)
            ''', (user_id, rating_id))

            cur.execute('''
                INSERT INTO rates (rating_id, movie_id)
                VALUES (%s, %s)
            ''', (rating_id, movie_id))

            notice = 'Rating added.'

    return go(user_id, 'ratings', notice)


if __name__ == '__main__':
    app.run(host='127.0.0.1', port=8000, debug=True)
